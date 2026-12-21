"""A campaign burst through the whole pipeline (campaign-burst ticket 11): every source
posts at once, with the same products over and over. Run with `pytest -m burst`.

Time is shortened fifteen times: a channel may get 20 messages in four seconds here,
where Telegram allows 20 a minute, and the fake Telegram answers 429 to one that gets
more. The waits a job makes for a channel's turn are shortened alike, so drafts let go of
their worker and come back for a booked turn, as they do in a real burst. The workers run
as in production, each queue with its own."""

import asyncio
import json
import time
from collections import Counter
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import text

from tests.conftest import OPERATOR_TELEGRAM_ID, LogIn, Portal, Webhook, master_channel_of
from tests.fake_daraz import FakeDaraz
from tests.fake_mtproto import FakeMtproto, FakePost
from tests.fake_telegram import FakeTelegram
from tests.fake_web import FakeWeb
from tests.review_helpers import press
from tests.test_auto_publish import DESTINATIONS, with_destinations
from tests.test_daraz_expiry import SESSION, connect
from tests.test_listened_posts import PHONE, listening
from tests.updates import entity

SOURCES = 50
POSTS_PER_SOURCE = 3
PRODUCTS = 40
POSTS = SOURCES * POSTS_PER_SOURCE
# A minute of Telegram's limits passes in this many seconds.
MINUTE = 4.0
# How long the whole burst may take to get through.
DEADLINE_SECONDS = 600.0
# What the pipeline must manage, in posts a (shortened) minute, so that it fails on a real
# slowdown and not on a slow machine.
# Shown in the master channel: 9.3 measured, run after run, which is what its limit
# allows (every draft is two messages there, and waits for a turn booked for it).
# Published by the first post of each product: 18.1 to 18.7 measured, of the 20 a
# destination channel may get.
CONVERSION_FLOOR = 7.0
PUBLISHING_FLOOR = 12.0

pytestmark = [
    pytest.mark.burst,
    pytest.mark.settings(
        telegram_bot_username="helper_test_bot",
        master_channel_interval_seconds=0.01,
        master_channel_max_per_window=20,
        master_channel_window_seconds=MINUTE,
        publishing_channel_interval_seconds=0.01,
        publishing_channel_max_per_window=20,
        publishing_channel_window_seconds=MINUTE,
        publishing_bot_max_per_second=1500,
        publishing_rights_check_reuse_seconds=300,
        merchant_call_gap_min_seconds=0.01,
        merchant_call_gap_max_seconds=0.02,
        listener_forward_gap_seconds=0.005,
        converting_message_max_waiting=5,
        # At this scale of time: how long a job waits for a turn on the spot (3 s), how
        # early it comes back for a booked one (2 s), and how late a worker may pick it
        # up (5 s).
        turn_wait_on_the_spot_seconds=0.2,
        turn_return_early_seconds=0.13,
        jobs_polling_interval_seconds=0.3,
        # An album's parts arrive while the workers run: they wait for each other.
        album_quiet_seconds=0.3,
    ),
]


def source(n: int) -> int:
    return -1003000000000 - n


def product(n: int) -> str:
    return f"https://www.daraz.com.bd/products/deal-i{700000 + n}.html"


def burst_post(n: int) -> tuple[FakePost, ...]:
    """The nth post of the burst: one of forty products, so most posts repeat one that
    another source posted already. Every tenth is an album of two photos."""
    url = product(n % PRODUCTS)
    caption = f"Deal {n}: {url}"
    link = [{"type": "url", "offset": len(caption) - len(url), "length": len(url)}]
    message_id = 100 + 2 * (n // SOURCES)
    if n % 10 == 0:
        return (
            FakePost(message_id, text=caption, entities=link, photo=f"photo-{n}-a"),
            FakePost(message_id + 1, photo=f"photo-{n}-b"),
        )
    return (FakePost(message_id, text=caption, entities=link),)


async def listening_to_every_source(
    log_in: LogIn, fake_mtproto: FakeMtproto, fake_telegram: FakeTelegram, fake_daraz: FakeDaraz
) -> Portal:
    """An operator listening to fifty channels in auto mode, with Daraz connected and
    three destination channels."""
    portal = await listening(log_in, fake_mtproto, channels=())
    await with_destinations(portal, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    for n in range(SOURCES):
        fake_mtproto.join(PHONE, source(n), f"Source {n}")
        switched = await portal.set_listened_channel(
            source(n), listening=True, approval_mode="auto_when_clean"
        )
        assert switched.status_code == 200, switched.text
    return portal


def _caption(payload: dict[str, Any]) -> str:
    """The text a post was sent with, wherever its method carries it."""
    if "media" in payload:
        return str(payload["media"][0]["caption"])
    return str(payload.get("text") or payload.get("caption"))


async def until(condition: Callable[[], bool], *, within: float) -> bool:
    """Whether `condition` comes true within so many seconds."""
    try:
        async with asyncio.timeout(within):
            while not condition():  # noqa: ASYNC110 (what is watched has no event)
                await asyncio.sleep(0.02)
    except TimeoutError:
        return False
    return True


async def unfinished(app: FastAPI) -> tuple[int, int]:
    """Drafts still being worked on, and jobs still waiting or running."""
    async with app.state.sessionmaker() as db:
        drafts = await db.scalar(
            text(
                "SELECT count(*) FROM drafts "
                "WHERE status IN ('collecting', 'converting', 'publishing')"
            )
        )
        jobs = await db.scalar(
            text("SELECT count(*) FROM procrastinate_jobs WHERE status IN ('todo', 'doing')")
        )
    return int(drafts or 0), int(jobs or 0)


async def test_a_campaign_burst_gets_through_whole_and_within_telegrams_limits(
    app: FastAPI,
    log_in: LogIn,
    send_update: Webhook,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    await listening_to_every_source(log_in, fake_mtproto, fake_telegram, fake_daraz)
    master = master_channel_of(OPERATOR_TELEGRAM_ID)
    # A little looser than the app's own limit, for the time a message takes to arrive.
    fake_telegram.enforce_channel_limit(max_messages=20, per_seconds=0.8 * MINUTE)
    app.state.jobs.start_worker()
    heard = False

    async def hear_the_burst() -> None:
        nonlocal heard
        # Every source's first post together, then their second, then their third.
        for round_ in range(POSTS_PER_SOURCE):
            await asyncio.gather(
                *(
                    fake_mtproto.post(source(n % SOURCES), *burst_post(n))
                    for n in range(round_ * SOURCES, (round_ + 1) * SOURCES)
                )
            )
        heard = True

    async def telegram_delivers_the_forwards() -> None:
        while not heard or fake_mtproto.undelivered():
            for forward in fake_mtproto.undelivered():
                for update in fake_mtproto.bot_updates(forward):
                    assert (await send_update(update)).status_code == 200
            await asyncio.sleep(0.01)

    started = time.monotonic()
    hearing = asyncio.create_task(hear_the_burst())
    delivering = asyncio.create_task(telegram_delivers_the_forwards())

    # In the middle of it, the operator rejects the first Duplicate shown for review.
    assert await until(lambda: bool(fake_telegram.review_summaries()), within=120)
    waiting_at_the_press = await unfinished(app)
    pressed = time.monotonic()
    await press(
        send_update, fake_telegram.review_summaries()[0], "Reject", presser=OPERATOR_TELEGRAM_ID
    )
    assert await until(lambda: bool(fake_telegram.calls("answerCallbackQuery")), within=5)
    answered_after = time.monotonic() - pressed

    await asyncio.gather(hearing, delivering)
    deadline = started + DEADLINE_SECONDS
    while time.monotonic() < deadline:
        if await unfinished(app) == (0, 0):
            break
        await asyncio.sleep(0.1)
    elapsed = time.monotonic() - started

    # Every post heard reached the bot, and none is left half-done: what remains are the
    # Duplicates waiting for the operator (one was rejected), and no job failed.
    assert len(fake_mtproto.forwards) == POSTS
    assert await unfinished(app) == (0, 0)
    async with app.state.sessionmaker() as db:
        drafts_left = (
            await db.execute(text("SELECT status, count(*) FROM drafts GROUP BY status"))
        ).all()
        failed_jobs = await db.scalar(
            text("SELECT count(*) FROM procrastinate_jobs WHERE status = 'failed'")
        )
    assert [tuple(row) for row in drafts_left] == [("ready", POSTS - PRODUCTS - 1)]
    assert failed_jobs == 0
    # One post of each product is published; the rest are Duplicates, shown for review.
    to_destinations = [
        r
        for r in fake_telegram.requests
        if r.delivered and r.method.startswith("send") and r.payload.get("chat_id") in DESTINATIONS
    ]
    per_destination = Counter(r.payload["chat_id"] for r in to_destinations)
    assert per_destination == dict.fromkeys(DESTINATIONS, PRODUCTS)
    assert len(fake_telegram.review_summaries()) == POSTS - PRODUCTS
    # Each delivery went out once: no destination got the same post twice.
    sent = Counter((r.payload["chat_id"], _caption(r.payload)) for r in to_destinations)
    assert len(sent) == len(DESTINATIONS) * PRODUCTS
    assert max(sent.values()) == 1
    # Daraz was asked once for each product.
    assert sorted(call.product_url for call in fake_daraz.calls) == sorted(
        product(n) for n in range(PRODUCTS)
    )
    # Telegram never had to say "too many requests". The button was pressed with work
    # waiting, and answered at once: not after a wait for a channel's turn (up to 3 s).
    assert fake_telegram.rate_limited == []
    assert waiting_at_the_press != (0, 0)
    assert answered_after < 0.5
    # Throughput, in posts a (shortened) minute.
    shown = [
        r.at
        for r in fake_telegram.requests
        if r.delivered and r.method.startswith("send") and r.payload.get("chat_id") == master
    ]
    converted_per_minute = POSTS / ((max(shown) - started) / MINUTE)
    published_per_minute = PRODUCTS / ((max(r.at for r in to_destinations) - started) / MINUTE)
    print(
        f"\nburst: {POSTS} posts in {elapsed:.1f} s; shown at {converted_per_minute:.1f} "
        f"and published at {published_per_minute:.1f} posts a shortened minute; "
        f"button answered after {answered_after * 1000:.0f} ms"
    )
    assert converted_per_minute >= CONVERSION_FLOOR
    assert published_per_minute >= PUBLISHING_FLOOR


# The mixed burst (`.scratch/freebie-links/` tickets 01, 03 and 04, `.scratch/social-links/`
# tickets 01 to 03, `.scratch/shop-links/` ticket 01): of every ten posts, one has a product
# and a Freebie link in sight, one a product and a Freebie link behind a short link, one
# only a Page link or, by turns, only a Shop link, one only a Freebie link, and five a
# product with a Social link line: Facebook and TikTok behind Bengali text, and in sight,
# by turns, WhatsApp or a Telegram invite, YouTube or an @mention, Instagram or a Gmail
# address.
_ROUTER = "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router"
FREEBIE = (
    f"{_ROUTER}?hybrid=1&wh_pid=%2Flazada%2Fchannel%2Fbd%2Fslash%2Fslash-share"
    "&taskId=54632759&ownerId=700555110010&dsource=share&sub_aff_id=social_share"
)
PAGES = 3
SHOPS = 2
FREEBIE_IN_SIGHT, FREEBIE_BEHIND_A_SHORT_LINK, PAGE_ONLY, FREEBIE_ONLY = 3, 6, 8, 9
WHATSAPP_LINE, YOUTUBE_LINE, FACEBOOK_LINE, INSTAGRAM_LINE, TIKTOK_LINE = 1, 2, 4, 5, 7
SOCIAL_LINES = (WHATSAPP_LINE, YOUTUBE_LINE, FACEBOOK_LINE, INSTAGRAM_LINE, TIKTOK_LINE)


def social_line(n: int) -> tuple[str, dict[str, Any]]:
    """The nth post's Social link line, and the link's entity (its offset within the
    line). Three kinds take turns by tens of posts."""
    kind, by_turns = n % 10, (n // 10) % 2 == 1
    if kind == FACEBOOK_LINE:
        line = "🎥 ভিডিও দেখুন"
        return line, entity("text_link", line, "ভিডিও দেখুন", url=f"https://fb.watch/v{n}/")
    if kind == TIKTOK_LINE:
        line = "👉 টিকটকে ফলো করুন"
        return line, entity("text_link", line, "ফলো করুন", url=f"https://vm.tiktok.com/Z{n}/")
    if kind == YOUTUBE_LINE and by_turns:
        line = f"👤 Admin: @burst_admin{n}"
        return line, entity("mention", line, f"@burst_admin{n}")
    if kind == INSTAGRAM_LINE and by_turns:
        line = f"📧 যোগাযোগ: burst{n}@gmail.com"
        return line, entity("email", line, f"burst{n}@gmail.com")
    in_sight = {
        (WHATSAPP_LINE, False): f"📢 Join our WhatsApp: https://chat.whatsapp.com/Src{n}",
        (WHATSAPP_LINE, True): f"📢 টেলিগ্রাম গ্রুপে জয়েন করুন: https://t.me/+burstInvite{n}",
        (YOUTUBE_LINE, False): f"▶️ Watch the review: https://youtu.be/v{n}",
        (INSTAGRAM_LINE, False): f"📸 Instagram: https://www.instagram.com/src{n}",
    }
    line = in_sight[(kind, by_turns)]
    return line, entity("url", line, line[line.index("https://") :])


def freebie_short_link(n: int) -> str:
    return f"https://s.daraz.com.bd/s.fb{n}"


def page(n: int, *, tracking: bool = True) -> str:
    """One of three campaign pages, as the nth post shares it: each with its own
    tracking, which is not part of the page."""
    clean = f"{_ROUTER}?hybrid=1&wh_pid=%2Flazada%2Fmegascenario%2Fbd%2Fsale-{n % PAGES}"
    return f"{clean}&spm=a2a0e.{n}&laz_token=t{n}&dsource=share" if tracking else clean


def shop_only(n: int) -> bool:
    """The post that would have only a Page link has only a Shop link, by turns."""
    return n % 10 == PAGE_ONLY and (n // 10) % 2 == 1


def shop(n: int, *, tracking: bool = True) -> str:
    """One of two sellers' shops, as the nth post shares it: each with its own tracking,
    which is not part of the shop."""
    clean = f"https://www.daraz.com.bd/shop/burst-shop-{(n // 20) % SHOPS}"
    if not tracking:
        return clean
    return f"{clean}?spm=a2a0e.{n}&laz_token=t{n}&exlaz=e_{n}&dsource=share&sub_id2={n}"


def _text_post(n: int, text: str, *urls: str) -> tuple[FakePost, ...]:
    full = " ".join([text, *urls])
    links = [{"type": "url", "offset": full.index(url), "length": len(url)} for url in urls]
    return (FakePost(100 + 2 * (n // SOURCES), text=full, entities=links),)


def mixed_post(n: int) -> tuple[FakePost, ...]:
    """The nth post of the mixed burst. A post with a product and a Freebie link has a
    product that no post without one has: it waits for the operator, its Freebie link
    removed. A post with only a Freebie link is skipped."""
    kind = n % 10
    if kind == FREEBIE_ONLY:
        return _text_post(n, f"Freebie {n}, help me claim it:", FREEBIE)
    if kind == FREEBIE_IN_SIGHT:
        return _text_post(n, f"Deal {n}, and help me win:", product(n % PRODUCTS), FREEBIE)
    if kind == FREEBIE_BEHIND_A_SHORT_LINK:
        return _text_post(
            n, f"Deal {n}, and help me win:", product(n % PRODUCTS), freebie_short_link(n)
        )
    if shop_only(n):
        return _text_post(n, f"Shop {n}:", shop(n))
    if kind == PAGE_ONLY:
        return _text_post(n, f"Sale {n}:", page(n))
    if kind in SOCIAL_LINES:
        [post] = burst_post(n)
        line, link = social_line(n)
        text = f"{post.text}\n{line}"
        # The caption has no emoji: its length is the line's offset in UTF-16 units too.
        link = {**link, "offset": len(post.text or "") + 1 + link["offset"]}
        return (FakePost(post.message_id, text=text, entities=[*post.entities, link]),)
    return burst_post(n)


async def test_a_burst_with_freebie_and_page_links_holds_or_skips_the_first_and_converts_the_second(
    app: FastAPI,
    log_in: LogIn,
    send_update: Webhook,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    fake_web: FakeWeb,
) -> None:
    await listening_to_every_source(log_in, fake_mtproto, fake_telegram, fake_daraz)
    kinds = Counter(n % 10 for n in range(POSTS))
    with_freebie = kinds[FREEBIE_IN_SIGHT] + kinds[FREEBIE_BEHIND_A_SHORT_LINK]
    shop_posts = sum(shop_only(n) for n in range(POSTS))
    page_posts, freebie_only = kinds[PAGE_ONLY] - shop_posts, kinds[FREEBIE_ONLY]
    assert shop_posts > SHOPS and page_posts > PAGES
    product_posts = [
        n
        for n in range(POSTS)
        if n % 10 not in (FREEBIE_IN_SIGHT, FREEBIE_BEHIND_A_SHORT_LINK, PAGE_ONLY, FREEBIE_ONLY)
    ]
    products = {n % PRODUCTS for n in product_posts}
    # No product of a post with a Freebie link is also in a post without one.
    held_products = {
        n % PRODUCTS
        for n in range(POSTS)
        if n % 10 in (FREEBIE_IN_SIGHT, FREEBIE_BEHIND_A_SHORT_LINK)
    }
    assert not products & held_products
    for n in range(POSTS):
        fake_web.redirect(freebie_short_link(n), FREEBIE)
    fake_telegram.enforce_channel_limit(max_messages=20, per_seconds=0.8 * MINUTE)
    app.state.jobs.start_worker()
    heard = False

    async def hear_the_burst() -> None:
        nonlocal heard
        for round_ in range(POSTS_PER_SOURCE):
            await asyncio.gather(
                *(
                    fake_mtproto.post(source(n % SOURCES), *mixed_post(n))
                    for n in range(round_ * SOURCES, (round_ + 1) * SOURCES)
                )
            )
        heard = True

    async def telegram_delivers_the_forwards() -> None:
        while not heard or fake_mtproto.undelivered():
            for forward in fake_mtproto.undelivered():
                for update in fake_mtproto.bot_updates(forward):
                    assert (await send_update(update)).status_code == 200
            await asyncio.sleep(0.01)

    started = time.monotonic()
    await asyncio.gather(hear_the_burst(), telegram_delivers_the_forwards())
    deadline = started + DEADLINE_SECONDS
    while time.monotonic() < deadline:
        if await unfinished(app) == (0, 0):
            break
        await asyncio.sleep(0.1)
    elapsed = time.monotonic() - started

    # The bot decides what becomes of a post with a Freebie link: every post is forwarded.
    assert len(fake_mtproto.forwards) == POSTS
    assert await unfinished(app) == (0, 0)
    async with app.state.sessionmaker() as db:
        drafts_left = (
            await db.execute(text("SELECT status, count(*) FROM drafts GROUP BY status"))
        ).all()
        failed_jobs = await db.scalar(
            text("SELECT count(*) FROM procrastinate_jobs WHERE status = 'failed'")
        )
    # Left, waiting for the operator: the Duplicates (every post after the first of a
    # product, of a page alone and of a shop alone), and every post whose Freebie link
    # was removed. The posts with only one left no draft.
    duplicates = (len(product_posts) - len(products)) + (page_posts - PAGES) + (shop_posts - SHOPS)
    assert [tuple(row) for row in drafts_left] == [("ready", duplicates + with_freebie)]
    assert failed_jobs == 0
    summaries = fake_telegram.review_summaries()
    assert len(summaries) == duplicates + with_freebie
    assert sum("🎁 Removed 1 Freebie link" in s.payload["text"] for s in summaries) == with_freebie
    # One note in the master channel for each post skipped.
    master = master_channel_of(OPERATOR_TELEGRAM_ID)
    notes = [
        r.payload["text"]
        for r in fake_telegram.requests
        if r.payload.get("chat_id") == master
        and r.payload.get("text", "").startswith("🎁 Skipped a post from ")
    ]
    assert len(notes) == freebie_only
    # Published: the first post of each product, of each page and of each shop.
    to_destinations = [
        r
        for r in fake_telegram.requests
        if r.delivered and r.method.startswith("send") and r.payload.get("chat_id") in DESTINATIONS
    ]
    per_destination = Counter(r.payload["chat_id"] for r in to_destinations)
    assert per_destination == dict.fromkeys(DESTINATIONS, len(products) + PAGES + SHOPS)
    sent = Counter((r.payload["chat_id"], _caption(r.payload)) for r in to_destinations)
    assert max(sent.values()) == 1
    # No Freebie link went anywhere, nor its short link, nor the text of a skipped post,
    # nor a Social link or its line; and no word in the operator chat.
    everything_sent = json.dumps([r.payload for r in fake_telegram.requests], ensure_ascii=False)
    assert "slash-share" not in everything_sent
    assert "s.fb" not in everything_sent
    assert "help me claim" not in everything_sent
    for forbidden in (
        "whatsapp.com",
        "youtu.be",
        "fb.watch",
        "instagram.com",
        "tiktok.com",
        "t.me/+burstInvite",
        "burst_admin",
        "@gmail.com",
        "Join our WhatsApp",
        "Watch the review",
        "ভিডিও দেখুন",
        "টিকটকে ফলো করুন",
        "টেলিগ্রাম গ্রুপে জয়েন করুন",
        "যোগাযোগ",
    ):
        assert forbidden not in everything_sent
    assert not [
        r for r in fake_telegram.requests if r.payload.get("chat_id") == OPERATOR_TELEGRAM_ID
    ]
    # Page links went out as the operator's affiliate links, without the tracking they
    # came with.
    page_captions = [c for (_, c) in sent if c.startswith("Sale ")]
    assert len(page_captions) == len(DESTINATIONS) * PAGES
    assert all("pages.daraz.com.bd" not in c and "s.daraz.com.bd/s." in c for c in page_captions)
    # So did Shop links.
    shop_captions = [c for (_, c) in sent if c.startswith("Shop ")]
    assert len(shop_captions) == len(DESTINATIONS) * SHOPS
    assert all("/shop/" not in c and "s.daraz.com.bd/s." in c for c in shop_captions)
    assert "exlaz" not in everything_sent
    # Daraz was asked once for each product, once for each page and once for each shop.
    assert sorted(call.product_url for call in fake_daraz.calls) == sorted(
        [product(n) for n in products | held_products]
        + [page(n, tracking=False) for n in range(PAGES)]
        + [shop(20 * n, tracking=False) for n in range(SHOPS)]
    )
    # Only the short links were fetched: a Freebie or Social link is known without
    # opening it.
    assert sorted(fake_web.requested) == sorted(
        freebie_short_link(n) for n in range(POSTS) if n % 10 == FREEBIE_BEHIND_A_SHORT_LINK
    )
    assert fake_telegram.rate_limited == []
    print(
        f"\nmixed burst: {POSTS} posts in {elapsed:.1f} s; {with_freebie} held with a "
        f"Freebie link removed, {freebie_only} skipped, {PAGES} pages of "
        f"{page_posts} Page link posts, {SHOPS} shops of {shop_posts} Shop link posts and "
        f"{len(products)} products published ({sum(kinds[k] for k in SOCIAL_LINES)} "
        f"posts with a Social link line), {duplicates} Duplicates held"
    )


# The burst with protected channels (`.scratch/protected-channels/`, ADR-0013): of the fifty
# sources, twenty are protected with Copy protected posts on, so their posts go to the bot
# as copies, each taking a while in the account's one line; five more become protected
# after their first post, and are not picked up from then on. One protected album has a
# file over the cap.

COPIED_SOURCES = 20
# Sources that switch protection on between the first round and the second.
TURNING_PROTECTED = range(45, 50)
# The post whose second photo is over the cap: an album of a copied source.
OVERSIZED = 10
# A copy downloads and uploads: 3 s of a real burst, at this scale of time.
COPY_SECONDS = 0.2


def protected_burst_post(n: int) -> tuple[FakePost, ...]:
    post = burst_post(n)
    if n == OVERSIZED:
        return (post[0], FakePost(post[1].message_id, photo="video-10", file_size=60 * 1024**2))
    return post


async def test_a_burst_with_protected_channels_copies_theirs_and_keeps_the_others_moving(
    app: FastAPI,
    log_in: LogIn,
    send_update: Webhook,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    fake_mtproto.protected.update(source(n) for n in range(COPIED_SOURCES))
    fake_mtproto.copy_seconds = COPY_SECONDS
    portal = await listening_to_every_source(log_in, fake_mtproto, fake_telegram, fake_daraz)
    for n in range(COPIED_SOURCES):
        switched = await portal.set_listened_channel(source(n), copy_protected=True)
        assert switched.status_code == 200, switched.text
    master = master_channel_of(OPERATOR_TELEGRAM_ID)
    fake_telegram.enforce_channel_limit(max_messages=20, per_seconds=0.8 * MINUTE)
    app.state.jobs.start_worker()
    heard = False

    async def hear_the_burst() -> None:
        nonlocal heard
        for round_ in range(POSTS_PER_SOURCE):
            if round_ == 1:
                for n in TURNING_PROTECTED:
                    fake_mtproto.protect(source(n))
            await asyncio.gather(
                *(
                    fake_mtproto.post(source(n % SOURCES), *protected_burst_post(n))
                    for n in range(round_ * SOURCES, (round_ + 1) * SOURCES)
                )
            )
        heard = True

    async def telegram_delivers_what_the_listener_sends() -> None:
        while not heard or fake_mtproto.undelivered():
            for sent in fake_mtproto.undelivered():
                for update in fake_mtproto.bot_updates(sent):
                    assert (await send_update(update)).status_code == 200
            await asyncio.sleep(0.01)

    started = time.monotonic()
    await asyncio.gather(hear_the_burst(), telegram_delivers_what_the_listener_sends())
    deadline = started + DEADLINE_SECONDS
    while time.monotonic() < deadline:
        if await unfinished(app) == (0, 0):
            break
        await asyncio.sleep(0.1)
    elapsed = time.monotonic() - started

    # What reached the bot: every post but the one over the cap and the two rounds of the
    # sources that became protected. The copied sources' posts as copies, the rest forwards.
    not_picked_up = len(TURNING_PROTECTED) * (POSTS_PER_SOURCE - 1)
    reached = POSTS - 1 - not_picked_up
    copies = [f for f in fake_mtproto.forwards if f.marker_text is not None]
    forwards = [f for f in fake_mtproto.forwards if f.marker_text is None]
    assert len(copies) == COPIED_SOURCES * POSTS_PER_SOURCE - 1
    assert len(forwards) == reached - len(copies)
    assert {f.from_chat_id for f in copies} == {source(n) for n in range(COPIED_SOURCES)}
    # Nothing of the oversized post was downloaded, and it left one note.
    assert not any(name.endswith(("-10-a", "video-10")) for name in fake_mtproto.downloaded)
    master_texts = [
        str(p.get("text")) for p in fake_telegram.posts("sendMessage") if p["chat_id"] == master
    ]
    assert [t for t in master_texts if t.startswith("Skipped")] == [
        "Skipped a post from Source 10: it has a file over 50 MB, which is not copied from a "
        "protected channel."
    ]
    # One alert for each source that became protected, however many posts it made after.
    alerts = [
        p["text"]
        for p in fake_telegram.posts("sendMessage")
        if p["chat_id"] == OPERATOR_TELEGRAM_ID and "Restrict saving content" in p["text"]
    ]
    assert sorted(alert.split(" has ")[0] for alert in alerts) == [
        f"⚠ Source {n}" for n in TURNING_PROTECTED
    ]
    # Every copy and its marker are gone from the listener's chat with the bot.
    deleted = {message_id for _, message_id in fake_mtproto.deleted_own}
    assert {i for f in copies for i in (f.marker_id, *f.forwarded_ids)} <= deleted
    # Nothing is left half-done; one post of each product is published and the rest wait
    # as Duplicates, copies and forwards alike.
    assert await unfinished(app) == (0, 0)
    async with app.state.sessionmaker() as db:
        drafts_left = (
            await db.execute(text("SELECT status, count(*) FROM drafts GROUP BY status"))
        ).all()
        failed_jobs = await db.scalar(
            text("SELECT count(*) FROM procrastinate_jobs WHERE status = 'failed'")
        )
        in_line = await db.scalar(
            text(
                "SELECT count(*) FROM listener_pickups "
                "WHERE matched = 0 AND jsonb_array_length(forwarded_message_ids) = 0"
            )
        )
    assert [tuple(row) for row in drafts_left] == [("ready", reached - PRODUCTS)]
    assert (failed_jobs, in_line) == (0, 0)
    to_destinations = [
        r
        for r in fake_telegram.requests
        if r.delivered and r.method.startswith("send") and r.payload.get("chat_id") in DESTINATIONS
    ]
    assert Counter(r.payload["chat_id"] for r in to_destinations) == dict.fromkeys(
        DESTINATIONS, PRODUCTS
    )
    sent = Counter((r.payload["chat_id"], _caption(r.payload)) for r in to_destinations)
    assert max(sent.values()) == 1
    assert len(fake_telegram.review_summaries()) == reached - PRODUCTS
    assert sorted(call.product_url for call in fake_daraz.calls) == sorted(
        product(n) for n in range(PRODUCTS)
    )
    assert fake_telegram.rate_limited == []
    # Throughput, and how long the account's line took: its copies go one at a time.
    shown = [
        r.at
        for r in fake_telegram.requests
        if r.delivered and r.method.startswith("send") and r.payload.get("chat_id") == master
    ]
    converted_per_minute = reached / ((max(shown) - started) / MINUTE)
    published_per_minute = PRODUCTS / ((max(r.at for r in to_destinations) - started) / MINUTE)
    line_cleared = max(f.at for f in fake_mtproto.forwards) - started
    last_forward = max(f.at for f in forwards) - started
    print(
        f"\nprotected burst: {reached} of {POSTS} posts reached the bot in {elapsed:.1f} s "
        f"({len(copies)} copies of {COPY_SECONDS} s each, {len(forwards)} forwards, 1 over the "
        f"cap, {not_picked_up} not picked up); the line was clear after {line_cleared:.1f} s, "
        f"the last forward left it after {last_forward:.1f} s; shown at "
        f"{converted_per_minute:.1f} and published at {published_per_minute:.1f} posts a "
        f"shortened minute"
    )
    assert converted_per_minute >= CONVERSION_FLOOR
    assert published_per_minute >= PUBLISHING_FLOOR
