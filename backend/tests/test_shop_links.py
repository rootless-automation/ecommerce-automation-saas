"""Shop links (`.scratch/shop-links/` ticket 01, the term in CONTEXT.md): a link to a
seller's shop on www.daraz.com.bd is converted into the operator's affiliate link like a
product link. A shop is not a product, so it does not count when spotting Duplicates."""

import pytest

from app.links.daraz import DarazAdapter
from tests.conftest import OPERATOR_TELEGRAM_ID, LogIn, RunJobs, Webhook
from tests.fake_daraz import ACCOUNT, FakeDaraz
from tests.fake_mtproto import FakeMtproto
from tests.fake_telegram import FakeTelegram
from tests.fake_web import FakeWeb
from tests.review_helpers import buttons, channel_posts, press
from tests.test_auto_publish import DESTINATIONS, published_to
from tests.test_listened_posts import DEALS_BD, GADGET_DEALS, deliver
from tests.test_page_links import (
    AIR_FRYER,
    auto_channels,
    channel_post,
    daraz_operator,
    hand_forward,
    previews,
)

pytestmark = pytest.mark.settings(telegram_bot_username="helper_test_bot")

SHOP_CLEAN = "https://www.daraz.com.bd/shop/jamunaelectronics"
SHOP_KEY = "daraz:shop:jamunaelectronics"
# The shop as another affiliate shared it from the app (2026-12-11).
SHOP = (
    f"{SHOP_CLEAN}?spm=a2a0e.store_product.more_popup.share_this_store&dsource=share"
    "&laz_share_info=7266568288_0_200_700009863871_7266570288_null"
    "&laz_token=055b232144b82fa78859c9c4ac003648"
    "&exlaz=e_Yrhpg9bEVy7Gip8qo24MCTY0dX4Aa2CjzxRL54tH%2B7nCXvTKdNAtBcNi06ohnaY7hbwbKoP1CjvW14"
    "%2F6SyO1uHQfWjsQewF2SPdvZ0DPOq0%3D&sub_aff_id=social_share&sub_id2=7266568288"
    "&sub_id3=700009863871&sub_id6=CPI_EXLAZ"
)

# (url, product key, clean URL): the shop's home, however it is written.
SHOPS = [
    (SHOP, SHOP_KEY, SHOP_CLEAN),
    (SHOP_CLEAN, SHOP_KEY, SHOP_CLEAN),
    (f"{SHOP_CLEAN}/", SHOP_KEY, SHOP_CLEAN),
    ("http://daraz.com.bd/shop/jamunaelectronics/#top", SHOP_KEY, SHOP_CLEAN),
    # A tab or section of the shop: the reader lands on the shop's home.
    (f"{SHOP_CLEAN}/?path=promotion-12345.htm", SHOP_KEY, SHOP_CLEAN),
    (f"{SHOP_CLEAN}?q=All-Products&from=wangpu&langFlag=en", SHOP_KEY, SHOP_CLEAN),
    # One shop, however its name is capitalised; the link keeps the name as written.
    (
        "https://www.daraz.com.bd/shop/JamunaElectronics",
        SHOP_KEY,
        "https://www.daraz.com.bd/shop/JamunaElectronics",
    ),
    (
        "https://www.daraz.com.bd/shop/walton_official.store-2",
        "daraz:shop:walton_official.store-2",
        "https://www.daraz.com.bd/shop/walton_official.store-2",
    ),
]


@pytest.mark.parametrize(("url", "product_key", "clean_url"), SHOPS)
def test_a_shop_link_names_the_shop_and_drops_everything_else(
    url: str, product_key: str, clean_url: str
) -> None:
    daraz = DarazAdapter()

    assert daraz.matches(url)
    product = daraz.extract(url)
    assert product is not None
    assert (product.key, product.clean_url) == (product_key, clean_url)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.daraz.com.bd/shop/",
        "https://www.daraz.com.bd/shop",
        # Deeper than a shop's home: not seen in posts yet.
        "https://www.daraz.com.bd/shop/jamunaelectronics/something/else",
        "https://www.daraz.com.bd/shop/jamuna%20electronics",
        "https://www.daraz.com.bd/shop/jamuna%0Aelectronics",
        "https://www.daraz.com.bd/shops/jamunaelectronics",
        # A shop path on the pages host is not a shop.
        "https://pages.daraz.com.bd/shop/jamunaelectronics",
    ],
)
def test_other_shop_shaped_links_name_nothing_to_convert(url: str) -> None:
    daraz = DarazAdapter()

    assert daraz.matches(url)
    assert daraz.extract(url) is None


def test_a_shop_name_too_long_for_the_key_gets_a_digest() -> None:
    daraz = DarazAdapter()
    name = "a" * 120

    product = daraz.extract(f"https://www.daraz.com.bd/shop/{name}?exlaz=someone")
    same = daraz.extract(f"https://www.daraz.com.bd/shop/{name.upper()}/")
    other = daraz.extract(f"https://www.daraz.com.bd/shop/{name}b")

    assert product is not None and same is not None and other is not None
    assert product.key.startswith("daraz:shop:sha256:") and len(product.key) <= 100
    assert product.clean_url == f"https://www.daraz.com.bd/shop/{name}"
    assert same.key == product.key
    assert other.key != product.key


async def test_a_shop_link_becomes_the_operators_affiliate_link(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)
    asked_before = len(fake_daraz.calls)

    await send_update(hand_forward("Jamuna's official store:", SHOP))
    await run_jobs()

    # Daraz was asked for the shop without the other affiliate's tracking.
    [call] = fake_daraz.calls[asked_before:]
    assert call.product_url == SHOP_CLEAN
    affiliate_link = fake_daraz.made_for(ACCOUNT, SHOP_CLEAN)
    assert previews(fake_telegram) == [f"Jamuna's official store: {affiliate_link}"]
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].split("\n")[:2] == ["Daraz ×1 ✓", f"• {SHOP_KEY}"]
    assert buttons(summary) == ["Publish now", "Reject"]


async def test_the_same_shop_shared_another_way_uses_the_link_made_before(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)
    asked_before = len(fake_daraz.calls)

    await send_update(hand_forward("Jamuna's official store:", SHOP))
    await run_jobs()
    await send_update(hand_forward("Fridges at", f"{SHOP_CLEAN}/?path=promotion-1.htm"))
    await run_jobs()

    assert len(fake_daraz.calls) == asked_before + 1
    affiliate_link = fake_daraz.made_for(ACCOUNT, SHOP_CLEAN)
    assert previews(fake_telegram) == [
        f"Jamuna's official store: {affiliate_link}",
        f"Fridges at {affiliate_link}",
    ]


async def test_a_shop_daraz_refuses_is_a_failed_link_published_with_its_clean_url(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)
    fake_daraz.refuse_next("This page can't be promoted")

    await send_update(hand_forward("Jamuna's official store:", SHOP))
    await run_jobs()

    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].split("\n")[:3] == [
        "Daraz ×1",
        "⚠ 1 of 1 link failed: Daraz refused to convert the link: This page can't be promoted",
        f"• {SHOP_KEY} ✗",
    ]
    assert buttons(summary) == ["Retry", "Publish anyway", "Reject"]
    # Not converted, but cleaned: the other affiliate is not credited.
    assert previews(fake_telegram) == [f"Jamuna's official store: {SHOP_CLEAN}"]

    await press(send_update, summary, "Publish anyway", presser=OPERATOR_TELEGRAM_ID)
    await run_jobs()

    published = channel_posts(fake_telegram, "sendMessage")
    assert published
    assert all(p["text"] == f"Jamuna's official store: {SHOP_CLEAN}" for p in published)


async def test_a_listened_post_with_only_the_shop_link_of_one_published_is_a_duplicate(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await auto_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)

    await fake_mtproto.post(DEALS_BD, channel_post(10, "Jamuna fridge sale:", SHOP))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(GADGET_DEALS, channel_post(20, "Jamuna TV sale at", SHOP_CLEAN))
    await deliver(fake_mtproto, send_update, run_jobs)

    # The shop and nothing else, again: the first goes out, the second waits.
    assert len(published_to(fake_telegram)) == len(DESTINATIONS)
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].startswith("Same products as a post from Deals BD")


async def test_a_shop_link_beside_a_product_does_not_hide_a_duplicate(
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
        GADGET_DEALS, channel_post(20, "Air fryer, more in the shop", AIR_FRYER, SHOP)
    )
    await deliver(fake_mtproto, send_update, run_jobs)

    assert len(published_to(fake_telegram)) == len(DESTINATIONS)
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].startswith("Same products as a post from Deals BD")


async def test_a_short_link_that_leads_to_a_shop_is_converted_as_that_shop(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    fake_web: FakeWeb,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)
    short = "https://s.daraz.com.bd/s.Y90fr?cc"
    # As Daraz's short links answer: a page whose script moves the browser on.
    fake_web.page(short, f'<html><script>window.location.href = "{SHOP}";</script></html>')

    await send_update(hand_forward("Jamuna's official store:", short))
    await run_jobs()

    assert previews(fake_telegram) == [
        f"Jamuna's official store: {fake_daraz.made_for(ACCOUNT, SHOP_CLEAN)}"
    ]
    # The shop's page itself is not fetched.
    assert fake_web.requested == [short]


async def test_a_daraz_link_that_is_none_of_them_says_so(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)
    search = "https://www.daraz.com.bd/catalog/?q=earbuds"

    await send_update(hand_forward("Earbuds:", search))
    await run_jobs()

    [summary] = fake_telegram.review_summaries()
    assert f"• {search} (not a product, page or shop)" in summary.payload["text"].split("\n")
