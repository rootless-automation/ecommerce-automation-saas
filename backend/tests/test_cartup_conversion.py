"""Cartup links in posts (.scratch/cartup, ticket 03): a Cartup product, shop or campaign
page is replaced by the operator's Affise short link, by the rules Daraz links follow."""

import httpx
import pytest

from tests.conftest import OPERATOR_TELEGRAM_ID, LogIn, Portal, RunJobs, Webhook
from tests.fake_affise import AFFILIATE_ID, API_KEY, OFFER_ID, FakeAffise
from tests.fake_daraz import ACCOUNT, FakeDaraz
from tests.fake_mtproto import FakeMtproto
from tests.fake_telegram import FakeTelegram
from tests.fake_web import FakeWeb
from tests.review_helpers import buttons, channel_posts, operator_with_channels, press
from tests.test_auto_publish import DESTINATIONS, published_to, with_destinations
from tests.test_daraz_expiry import SESSION, connect
from tests.test_listened_posts import DEALS_BD, GADGET_DEALS, deliver, listening
from tests.test_page_links import AIR_FRYER, channel_post, hand_forward, previews

pytestmark = pytest.mark.settings(telegram_bot_username="helper_test_bot")

KETTLE_PATH = "/product/noha_electric_kettle_18_liter_950843133264731_7wxnzs"
TEA_PATH = "/product/mug_free_seylon_family_blend_tea_400g"
SHOP_PATH = "/shop/tenda_official"
PAGE_PATH = "/sl-dpb/mega/mega-16-off-voucher"
# As another affiliate's short link leads to them: with that click's ID.
KETTLE = f"https://cartup.com{KETTLE_PATH}?clickid=6b224305693073000179c449"
TEA = f"https://cartup.com{TEA_PATH}?clickid=6b224068d9505f00014c90cd"
SHOP = f"https://cartup.com{SHOP_PATH}?clickid=6b224304d56b0c0001576a3c"
PAGE = f"https://cartup.com{PAGE_PATH}?clickid=6b22404a8d3e840001318d0a"
KETTLE_KEY = f"cartup:{KETTLE_PATH.removeprefix('/product/')}"


async def cartup_operator(
    log_in: LogIn, fake_telegram: FakeTelegram, fake_affise: FakeAffise
) -> Portal:
    portal = await operator_with_channels(log_in, fake_telegram)
    await connect_cartup(portal, fake_affise)
    return portal


async def connect_cartup(portal: Portal, fake_affise: FakeAffise, api_key: str = API_KEY) -> None:
    fake_affise.issue_key(api_key)
    saved = await portal.connect("cartup", api_key)
    assert saved.status_code == 200, saved.text


async def auto_channels(
    log_in: LogIn, fake_mtproto: FakeMtproto, fake_telegram: FakeTelegram, fake_affise: FakeAffise
) -> Portal:
    """Listening to Deals BD and Gadget Deals, both on auto-publish, with Cartup connected
    and destination channels."""
    portal = await listening(log_in, fake_mtproto, channels=(DEALS_BD, GADGET_DEALS))
    await with_destinations(portal, fake_telegram)
    await connect_cartup(portal, fake_affise)
    for chat_id in (DEALS_BD, GADGET_DEALS):
        changed = await portal.set_listened_channel(chat_id, approval_mode="auto_when_clean")
        assert changed.status_code == 200, changed.text
    return portal


def summary_lines(fake: FakeTelegram) -> list[str]:
    [summary] = fake.review_summaries()
    lines: list[str] = summary.payload["text"].split("\n")
    return lines


async def test_a_product_a_shop_and_a_page_become_the_operators_short_links(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await cartup_operator(log_in, fake_telegram, fake_affise)

    await send_update(hand_forward("Kettle, the shop, and 16% off:", KETTLE, SHOP, PAGE))
    await run_jobs()

    # Affise was asked for each page's path alone, as the operator.
    assert [(c.path, c.affiliate_id, c.offer_id, c.api_key) for c in fake_affise.calls] == [
        (path, AFFILIATE_ID, OFFER_ID, API_KEY) for path in (KETTLE_PATH, SHOP_PATH, PAGE_PATH)
    ]
    links = [fake_affise.made_for(path) for path in (KETTLE_PATH, SHOP_PATH, PAGE_PATH)]
    assert all(link.startswith("https://cartup.trk2afse.com/") for link in links)
    assert previews(fake_telegram) == ["Kettle, the shop, and 16% off: " + " ".join(links)]
    assert summary_lines(fake_telegram)[:4] == [
        "Cartup ×3 ✓",
        f"• {KETTLE_KEY}",
        "• cartup:shop:tenda_official",
        f"• cartup:page:{PAGE_PATH}",
    ]
    [summary] = fake_telegram.review_summaries()
    assert buttons(summary) == ["Publish now", "Reject"]


async def test_a_dashboard_page_becomes_the_operators_short_link(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await cartup_operator(log_in, fake_telegram, fake_affise)

    await send_update(
        hand_forward("Collect your vouchers:", "https://cartup.com/dashboard/vouchers?clickid=6b22")
    )
    await run_jobs()

    assert [c.path for c in fake_affise.calls] == ["/dashboard/vouchers"]
    link = fake_affise.made_for("/dashboard/vouchers")
    assert previews(fake_telegram) == [f"Collect your vouchers: {link}"]
    assert summary_lines(fake_telegram)[:2] == ["Cartup ×1 ✓", "• cartup:page:/dashboard/vouchers"]


@pytest.mark.parametrize(
    "tracking_link",
    [
        "https://cartup.trk2afse.com/UKvAE0",
        "https://cartup.trk2afse.com/click?pid=99&offer_id=7&path="
        + KETTLE_PATH.replace("/", "%2F"),
    ],
)
async def test_another_affiliates_tracking_link_is_followed_and_converted_as_its_target(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    fake_web: FakeWeb,
    send_update: Webhook,
    run_jobs: RunJobs,
    tracking_link: str,
) -> None:
    await cartup_operator(log_in, fake_telegram, fake_affise)
    fake_web.redirect(tracking_link, KETTLE)

    await send_update(hand_forward("Kettle deal:", tracking_link))
    await run_jobs()

    [call] = fake_affise.calls
    assert call.path == KETTLE_PATH
    assert previews(fake_telegram) == [f"Kettle deal: {fake_affise.made_for(KETTLE_PATH)}"]
    # The product's page itself is not fetched.
    assert fake_web.requested == [tracking_link]


async def test_the_same_product_again_uses_the_link_made_before(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await cartup_operator(log_in, fake_telegram, fake_affise)

    await send_update(hand_forward("Kettle deal:", KETTLE))
    await run_jobs()
    await send_update(hand_forward("Kettle again:", f"https://www.cartup.com{KETTLE_PATH}/"))
    await run_jobs()

    assert len(fake_affise.calls) == 1
    link = fake_affise.made_for(KETTLE_PATH)
    assert previews(fake_telegram) == [f"Kettle deal: {link}", f"Kettle again: {link}"]


async def test_without_a_connection_cartup_links_fail_until_the_key_is_pasted(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await operator_with_channels(log_in, fake_telegram)

    await send_update(hand_forward("Kettle deal:", KETTLE))
    await run_jobs()

    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].split("\n")[:3] == [
        "Cartup ×1",
        "⚠ 1 of 1 link failed: Cartup isn't connected. Paste your API key in the portal.",
        f"• {KETTLE_KEY} ✗",
    ]
    assert buttons(summary) == ["Retry", "Publish anyway", "Reject"]
    # Not converted, but cleaned: the other affiliate's click is gone.
    assert previews(fake_telegram) == [f"Kettle deal: https://cartup.com{KETTLE_PATH}"]
    assert fake_affise.sent == []

    await connect_cartup(portal, fake_affise)
    await press(send_update, summary, "Retry", presser=OPERATOR_TELEGRAM_ID)
    await run_jobs()

    assert fake_telegram.review_summaries()[-1].payload["text"].startswith("Cartup ×1 ✓")
    assert fake_affise.made_for(KETTLE_PATH)


async def test_a_refused_key_mid_post_expires_the_connection_and_fails_the_rest_fast(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await cartup_operator(log_in, fake_telegram, fake_affise)
    asked_before = len(fake_affise.sent)
    fake_affise.revoke_key()

    await send_update(hand_forward("Kettle and tea:", KETTLE, TEA))
    await run_jobs()

    assert summary_lines(fake_telegram)[1] == "⚠ 2 of 2 links failed: connection expired"
    # The first link found the key refused; the second did not ask.
    assert len(fake_affise.sent) == asked_before + 1
    assert (await portal.connection("cartup")).json()["status"] == "expired"
    alerts = [
        p["text"]
        for p in fake_telegram.calls("sendMessage")
        if p["text"].startswith("⚠ Your Cartup connection has expired")
    ]
    assert len(alerts) == 1
    assert "Copy the key from Profile → Security on cartup.affise.com" in alerts[0]


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(500, json={"status": 2, "error": "Internal error"}),
        httpx.Response(200, json={"status": 1}),
    ],
)
async def test_a_link_affise_does_not_shorten_is_a_failed_link_published_with_its_clean_url(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    send_update: Webhook,
    run_jobs: RunJobs,
    answer: httpx.Response,
) -> None:
    portal = await cartup_operator(log_in, fake_telegram, fake_affise)
    fake_affise.answer_next(answer)

    await send_update(hand_forward("Kettle deal:", KETTLE))
    await run_jobs()

    [summary] = fake_telegram.review_summaries()
    lines = summary.payload["text"].split("\n")
    assert lines[1].startswith("⚠ 1 of 1 link failed: Cartup")
    assert buttons(summary) == ["Retry", "Publish anyway", "Reject"]
    assert (await portal.connection("cartup")).json()["status"] == "active"

    await press(send_update, summary, "Publish anyway", presser=OPERATOR_TELEGRAM_ID)
    await run_jobs()

    published = channel_posts(fake_telegram, "sendMessage")
    assert published
    # The clean URL: never the long tracking link, never the other affiliate's click.
    assert all(p["text"] == f"Kettle deal: https://cartup.com{KETTLE_PATH}" for p in published)


async def test_a_post_with_a_daraz_and_a_cartup_link_converts_each_with_its_own_connection(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await cartup_operator(log_in, fake_telegram, fake_affise)
    await connect(portal, fake_daraz, SESSION)

    await send_update(hand_forward("Air fryer, or a kettle:", AIR_FRYER, KETTLE))
    await run_jobs()

    assert previews(fake_telegram) == [
        "Air fryer, or a kettle: "
        f"{fake_daraz.made_for(ACCOUNT, AIR_FRYER)} {fake_affise.made_for(KETTLE_PATH)}"
    ]
    assert summary_lines(fake_telegram)[:4] == [
        "Daraz ×1 ✓",
        "• daraz:123456",
        "Cartup ×1 ✓",
        f"• {KETTLE_KEY}",
    ]
    # Each merchant got its own credentials and its own link only.
    assert [c.product_url for c in fake_daraz.calls] == [AIR_FRYER]
    assert [c.path for c in fake_affise.calls] == [KETTLE_PATH]


async def test_one_merchants_expired_connection_does_not_stop_the_others_links(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await cartup_operator(log_in, fake_telegram, fake_affise)
    await connect(portal, fake_daraz, SESSION)
    fake_affise.revoke_key()

    await send_update(hand_forward("Air fryer, or a kettle:", AIR_FRYER, KETTLE))
    await run_jobs()

    assert previews(fake_telegram) == [
        "Air fryer, or a kettle: "
        f"{fake_daraz.made_for(ACCOUNT, AIR_FRYER)} https://cartup.com{KETTLE_PATH}"
    ]
    lines = summary_lines(fake_telegram)
    assert lines[0] == "Daraz ×1 ✓"
    assert lines[2:4] == ["Cartup ×1", "⚠ 1 of 1 link failed: connection expired"]
    assert (await portal.connection("daraz")).json()["status"] == "active"
    assert (await portal.connection("cartup")).json()["status"] == "expired"


async def test_a_listened_cartup_post_auto_publishes_and_its_copy_is_a_duplicate(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await auto_channels(log_in, fake_mtproto, fake_telegram, fake_affise)

    await fake_mtproto.post(DEALS_BD, channel_post(10, "Kettle deal", KETTLE))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(
        GADGET_DEALS, channel_post(20, "Kettle, more in the shop", KETTLE, SHOP)
    )
    await deliver(fake_mtproto, send_update, run_jobs)

    published = [
        p["text"] for p in fake_telegram.posts("sendMessage") if p["chat_id"] in DESTINATIONS
    ]
    assert published == [f"Kettle deal {fake_affise.made_for(KETTLE_PATH)}"] * len(DESTINATIONS)
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].startswith("Same products as a post from Deals BD")


async def test_a_listened_post_with_the_same_cartup_shop_and_page_as_one_published_is_a_duplicate(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await auto_channels(log_in, fake_mtproto, fake_telegram, fake_affise)

    await fake_mtproto.post(DEALS_BD, channel_post(10, "Tenda sale:", SHOP, PAGE))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(GADGET_DEALS, channel_post(20, "Routers at", SHOP, PAGE))
    await deliver(fake_mtproto, send_update, run_jobs)

    assert len(published_to(fake_telegram)) == len(DESTINATIONS)
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].startswith("Same products as a post from Deals BD")


async def test_listened_cartup_posts_are_skipped_and_counted_while_cartup_is_expired(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await auto_channels(log_in, fake_mtproto, fake_telegram, fake_affise)
    fake_affise.revoke_key()
    await portal.test_connection("cartup")
    await run_jobs()

    await fake_mtproto.post(DEALS_BD, channel_post(10, "Kettle deal", KETTLE))
    await deliver(fake_mtproto, send_update, run_jobs)

    assert published_to(fake_telegram) == []
    assert fake_telegram.review_summaries() == []

    await connect_cartup(portal, fake_affise)
    await run_jobs()

    notes = [p["text"] for p in fake_telegram.calls("sendMessage")]
    assert (
        "Skipped 1 Cartup post from listened channels while your Cartup connection was expired."
        in notes
    )


async def test_a_cartup_link_that_is_none_of_them_says_so(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await cartup_operator(log_in, fake_telegram, fake_affise)
    category = "https://cartup.com/category/watches"

    await send_update(hand_forward("Watches:", category))
    await run_jobs()

    assert f"• {category} (not a product, page or shop)" in summary_lines(fake_telegram)
    assert fake_affise.calls == []


async def test_health_reports_each_operators_cartup_connection(
    client: httpx.AsyncClient,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
) -> None:
    await cartup_operator(log_in, fake_telegram, fake_affise)

    body = (await client.get("/health")).json()

    assert sorted((c["merchant"], c["status"]) for c in body["connections"]) == [
        ("cartup", "active"),
        ("daraz", "not_connected"),
    ]
