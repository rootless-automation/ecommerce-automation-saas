"""Page links (`.scratch/freebie-links/` ticket 03, the term in CONTEXT.md): a link to a
Daraz campaign or feature page on pages.daraz.com.bd is converted into the operator's
affiliate link like a product link. A page is not a product, so it does not count when
spotting Duplicates."""

import pytest

from tests.conftest import OPERATOR_TELEGRAM_ID, LogIn, Portal, RunJobs, Webhook, master_channel_of
from tests.fake_daraz import ACCOUNT, FakeDaraz
from tests.fake_mtproto import FakeMtproto, FakePost
from tests.fake_telegram import FakeTelegram
from tests.fake_web import FakeWeb
from tests.review_helpers import buttons, channel_posts, operator_with_channels, press
from tests.test_auto_publish import DESTINATIONS, published_to, with_destinations
from tests.test_daraz_expiry import SESSION, connect
from tests.test_listened_posts import DEALS_BD, GADGET_DEALS, deliver, listening
from tests.updates import entity, forwarded_post

pytestmark = pytest.mark.settings(telegram_bot_username="helper_test_bot")

MASTER = master_channel_of(OPERATOR_TELEGRAM_ID)
ROUTER = "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router"
SALE_PAGE = "%2Flazada%2Fmegascenario%2Fbd%2F12-12-sale-2026%2F12-12-sale"
SALE_KEY = "daraz:page:/lazada/megascenario/bd/12-12-sale-2026/12-12-sale"
# The 12.12 page as another affiliate shared it, and without their tracking.
SALE = (
    f"{ROUTER}?hybrid=1&at_iframe=1&wh_pid={SALE_PAGE}&exlaz=e_TIEF94&dsource=share"
    "&laz_share_info=7066658284_1_9300_700009863871_7066660284_copy-shareoffer"
    "&laz_token=b1656484b345dda1bf3fad725380cbf5&spm=a2a0e.tm80335411.campaignbanner.1"
)
SALE_CLEAN = f"{ROUTER}?hybrid=1&at_iframe=1&wh_pid={SALE_PAGE}"
AIR_FRYER = "https://www.daraz.com.bd/products/air-fryer-i123456.html"


def hand_forward(text: str, *urls: str) -> dict[str, object]:
    full = " ".join([text, *urls])
    return forwarded_post(
        OPERATOR_TELEGRAM_ID, text=full, entities=[entity("url", full, url) for url in urls]
    )


def channel_post(message_id: int, text: str, *urls: str) -> FakePost:
    full = " ".join([text, *urls])
    return FakePost(message_id, text=full, entities=[entity("url", full, url) for url in urls])


def previews(fake: FakeTelegram) -> list[str]:
    """The text of each draft's post in the master channel."""
    return [
        p["text"]
        for p in fake.posts("sendMessage")
        if p["chat_id"] == MASTER and p["text"] != "Converting…"
    ]


async def daraz_operator(
    log_in: LogIn, fake_telegram: FakeTelegram, fake_daraz: FakeDaraz
) -> Portal:
    portal = await operator_with_channels(log_in, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    return portal


async def test_a_page_link_becomes_the_operators_affiliate_link(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)
    asked_before = len(fake_daraz.calls)

    await send_update(hand_forward("12.12 is live:", SALE))
    await run_jobs()

    # Daraz was asked for the page without the other affiliate's tracking.
    [call] = fake_daraz.calls[asked_before:]
    assert call.product_url == SALE_CLEAN
    affiliate_link = fake_daraz.made_for(ACCOUNT, SALE_CLEAN)
    assert previews(fake_telegram) == [f"12.12 is live: {affiliate_link}"]
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].split("\n")[:2] == ["Daraz ×1 ✓", f"• {SALE_KEY}"]
    assert buttons(summary) == ["Publish now", "Reject"]


async def test_the_same_page_shared_another_way_uses_the_link_made_before(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)
    asked_before = len(fake_daraz.calls)

    await send_update(hand_forward("12.12 is live:", SALE))
    await run_jobs()
    # Other display parameters, someone else's tracking: the same page.
    await send_update(
        hand_forward("Sale!", f"{ROUTER}?wh_pid={SALE_PAGE}&pha=true&sub_aff_id=social_share")
    )
    await run_jobs()

    assert len(fake_daraz.calls) == asked_before + 1
    affiliate_link = fake_daraz.made_for(ACCOUNT, SALE_CLEAN)
    assert previews(fake_telegram) == [
        f"12.12 is live: {affiliate_link}",
        f"Sale! {affiliate_link}",
    ]


async def test_a_page_daraz_refuses_is_a_failed_link_published_with_its_clean_url(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)
    fake_daraz.refuse_next("This page can't be promoted")

    await send_update(hand_forward("12.12 is live:", SALE))
    await run_jobs()

    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].split("\n")[:3] == [
        "Daraz ×1",
        "⚠ 1 of 1 link failed: Daraz refused to convert the link: This page can't be promoted",
        f"• {SALE_KEY} ✗",
    ]
    assert buttons(summary) == ["Retry", "Publish anyway", "Reject"]
    # Not converted, but cleaned: the other affiliate is not credited.
    assert previews(fake_telegram) == [f"12.12 is live: {SALE_CLEAN}"]

    await press(send_update, summary, "Publish anyway", presser=OPERATOR_TELEGRAM_ID)
    await run_jobs()

    published = channel_posts(fake_telegram, "sendMessage")
    assert published and all(p["text"] == f"12.12 is live: {SALE_CLEAN}" for p in published)


async def test_a_listened_post_with_only_a_page_link_is_picked_up(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await listening(log_in, fake_mtproto)
    await connect(portal, fake_daraz, SESSION)

    await fake_mtproto.post(DEALS_BD, channel_post(10, "12.12 is live:", SALE))
    assert len(fake_mtproto.forwards) == 1
    await deliver(fake_mtproto, send_update, run_jobs)

    [summary] = fake_telegram.review_summaries()
    assert "From Deals BD" in summary.payload["text"]
    assert previews(fake_telegram) == [f"12.12 is live: {fake_daraz.made_for(ACCOUNT, SALE_CLEAN)}"]


async def auto_channels(
    log_in: LogIn, fake_mtproto: FakeMtproto, fake_telegram: FakeTelegram, fake_daraz: FakeDaraz
) -> None:
    """Listening to Deals BD and Gadget Deals, both on auto-publish, with Daraz connected
    and destination channels."""
    portal = await listening(log_in, fake_mtproto, channels=(DEALS_BD, GADGET_DEALS))
    await with_destinations(portal, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    for chat_id in (DEALS_BD, GADGET_DEALS):
        changed = await portal.set_listened_channel(chat_id, approval_mode="auto_when_clean")
        assert changed.status_code == 200, changed.text


async def test_a_listened_post_with_only_the_page_link_of_one_published_is_a_duplicate(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await auto_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)

    await fake_mtproto.post(DEALS_BD, channel_post(10, "12.12 is live:", SALE))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(GADGET_DEALS, channel_post(20, "Today's vouchers at", SALE))
    await deliver(fake_mtproto, send_update, run_jobs)

    # The page and nothing else, again: the first goes out, the second waits.
    assert len(published_to(fake_telegram)) == len(DESTINATIONS)
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].startswith("Same products as a post from Deals BD")


async def test_a_page_link_beside_a_product_does_not_hide_a_duplicate(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await auto_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)

    await fake_mtproto.post(DEALS_BD, channel_post(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(
        GADGET_DEALS, channel_post(20, "Air fryer, more in the sale", AIR_FRYER, SALE)
    )
    await deliver(fake_mtproto, send_update, run_jobs)

    assert len(published_to(fake_telegram)) == len(DESTINATIONS)
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].startswith("Same products as a post from Deals BD")


async def test_a_short_link_that_leads_to_a_page_is_converted_as_that_page(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    fake_web: FakeWeb,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)
    short = "https://s.daraz.com.bd/s.YQ8dy?cc"
    # As Daraz's short links answer: a page whose script moves the browser on.
    fake_web.page(short, f'<html><script>window.location.href = "{SALE}";</script></html>')

    await send_update(hand_forward("12.12 is live:", short))
    await run_jobs()

    assert previews(fake_telegram) == [f"12.12 is live: {fake_daraz.made_for(ACCOUNT, SALE_CLEAN)}"]
    # The page itself is not fetched.
    assert fake_web.requested == [short]


async def test_a_page_link_beside_a_freebie_link_is_kept_and_the_freebie_link_removed(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)
    freebie = f"{ROUTER}?hybrid=1&wh_pid=%2Flazada%2Fchannel%2Fbd%2Fslash%2Fslash-share&taskId=1"

    await send_update(hand_forward("Sale, and help me win", SALE, freebie))
    await run_jobs()

    # A Page link counts as something to convert (freebie-links ticket 04).
    affiliate_link = fake_daraz.made_for(ACCOUNT, SALE_CLEAN)
    assert previews(fake_telegram) == [f"Sale, and help me win {affiliate_link}"]
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].split("\n")[:2] == ["Daraz ×1 ✓", f"• {SALE_KEY}"]
