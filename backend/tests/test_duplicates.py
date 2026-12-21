"""Duplicates (ADR-0008, ADR-0011; `.scratch/duplicates/` and
`.scratch/duplicates-decided/`): a post picked up from a listened channel with the same
set of product keys as a post decided within the operator's duplicate window (24 hours
unless they change it) is posted in the master channel but never auto-publishes, and its
review summary names the decided post and what happened to it. A post that is only
waiting blocks nothing; when it is decided, the other waiting copies get the note. Posts
forwarded by hand are never Duplicates."""

import asyncio
import re

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, text

from app import duplicates
from app.links.content import Location, LocationKind
from app.links.pipeline import LinkResult, LinkStatus
from app.models import Draft, RememberedPost
from tests.conftest import OPERATOR_TELEGRAM_ID, TICK_SECRET, LogIn, Portal, RunJobs, Webhook
from tests.fake_daraz import FakeDaraz
from tests.fake_mtproto import FakeMtproto, FakePost
from tests.fake_telegram import FakeTelegram, SentRequest
from tests.review_helpers import buttons, press
from tests.test_auto_publish import DESTINATIONS, published_to, with_destinations
from tests.test_daraz_expiry import SESSION, connect
from tests.test_listened_posts import DEALS_BD, GADGET_DEALS, deliver, listening
from tests.updates import entity, forwarded_post

pytestmark = pytest.mark.settings(telegram_bot_username="helper_test_bot")

AIR_FRYER = "https://www.daraz.com.bd/products/air-fryer-i123456.html"
KETTLE = "https://www.daraz.com.bd/products/kettle-i222333.html"
PAN = "https://www.daraz.com.bd/products/pan-i333444.html"
LAMP = "https://www.daraz.com.bd/products/lamp-i444555.html"
# A seller's shop on Daraz (a Shop link).
STORE = "https://www.daraz.com.bd/shop/walton-official-store/"
# A Daraz campaign page (a Page link).
SALE = "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?wh_pid=/lazada/channel/bd/12-12/main"
# A Daraz page that is neither: its link stays unresolved, with no product key.
SEARCH = "https://www.daraz.com.bd/catalog/?q=kettle"


def deal(message_id: int, text: str, *urls: str) -> FakePost:
    """A post in a channel: `text`, then its links."""
    full = " ".join([text, *urls])
    return FakePost(message_id, text=full, entities=[entity("url", full, url) for url in urls])


def hand_forward(text: str, *urls: str) -> dict[str, object]:
    full = " ".join([text, *urls])
    return forwarded_post(
        OPERATOR_TELEGRAM_ID, text=full, entities=[entity("url", full, url) for url in urls]
    )


async def two_channels(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    *,
    deals_bd: str = "auto_when_clean",
    gadget_deals: str = "auto_when_clean",
) -> Portal:
    """Listening to Deals BD and Gadget Deals, each in its approval mode, with Daraz
    connected and three destinations."""
    portal = await listening(log_in, fake_mtproto, channels=(DEALS_BD, GADGET_DEALS))
    await with_destinations(portal, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    for chat_id, mode in ((DEALS_BD, deals_bd), (GADGET_DEALS, gadget_deals)):
        changed = await portal.set_listened_channel(chat_id, approval_mode=mode)
        assert changed.status_code == 200, changed.text
    return portal


def auto_published(fake: FakeTelegram) -> int:
    return len(published_to(fake)) // len(DESTINATIONS)


async def set_window(portal: Portal, hours: int | None) -> httpx.Response:
    return await portal.http.put(
        "/api/publishing-settings",
        json={"duplicate_window_hours": hours},
        headers={"X-CSRF-Token": portal.csrf_token},
    )


async def hours_pass(app: FastAPI, hours: int) -> None:
    """Every remembered post arrived (and was decided) `hours` earlier than it did."""
    async with app.state.sessionmaker() as db:
        await db.execute(
            text(
                "UPDATE remembered_posts SET arrived_at = arrived_at - make_interval(hours => :h),"
                " decided_at = decided_at - make_interval(hours => :h)"
            ),
            {"h": hours},
        )
        await db.commit()


def summaries(fake: FakeTelegram) -> list[SentRequest]:
    """The review summaries as first sent, one per draft shown (not their redraws)."""
    return [s for s in fake.review_summaries() if s.method == "sendMessage"]


def text_now(fake: FakeTelegram, summary: SentRequest) -> str:
    """What a review summary says now: as sent, or as last edited."""
    edits = [
        e["text"]
        for e in fake.calls("editMessageText")
        if e["message_id"] == summary.message_id and e["chat_id"] == summary.payload["chat_id"]
    ]
    return str(edits[-1] if edits else summary.payload["text"])


def notes(fake: FakeTelegram) -> list[str]:
    """The duplicate note of each review summary that has one now (its first line)."""
    firsts = [text_now(fake, s).split("\n")[0] for s in summaries(fake)]
    return [line for line in firsts if line.startswith("Same products as")]


PUBLISHED_AT = r"published at (\d+ \w{3}, )?\d\d:\d\d"


async def test_the_same_product_from_a_second_channel_waits_with_a_note(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)

    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    # Other words, and another affiliate's tracking on the link.
    await fake_mtproto.post(
        GADGET_DEALS, deal(20, "🔥 Fryer, today only!", f"{AIR_FRYER}?laz_trackid=2:mm_1&spm=x")
    )
    await deliver(fake_mtproto, send_update, run_jobs)

    assert auto_published(fake_telegram) == 1
    [summary] = fake_telegram.review_summaries()
    lines = summary.payload["text"].split("\n")
    assert re.fullmatch(r"Same products as a post from Deals BD, published at \d\d:\d\d", lines[0])
    assert lines[1] == "From Gadget Deals"
    assert buttons(summary) == ["Publish now", "Reject"]


async def test_products_are_compared_as_a_set(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)
    await fake_mtproto.post(DEALS_BD, deal(10, "Kitchen picks", AIR_FRYER, KETTLE, PAN))
    await deliver(fake_mtproto, send_update, run_jobs)

    # One of its products alone, and the same with one more: other posts.
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer", AIR_FRYER))
    await fake_mtproto.post(GADGET_DEALS, deal(21, "Picks", AIR_FRYER, KETTLE, PAN, LAMP))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 3
    assert notes(fake_telegram) == []

    # In another order, with one linked twice: the same set.
    await fake_mtproto.post(GADGET_DEALS, deal(22, "Top three", PAN, AIR_FRYER, KETTLE, PAN))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 3
    assert len(notes(fake_telegram)) == 1


async def test_a_waiting_post_blocks_nothing_and_gets_the_note_when_its_copy_publishes(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    # The reported case: ignored in a Manual channel, then the same deal from an Auto one.
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz, deals_bd="manual")
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    [waiting] = summaries(fake_telegram)
    assert notes(fake_telegram) == []

    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)

    assert auto_published(fake_telegram) == 1
    assert summaries(fake_telegram) == [waiting]
    lines = text_now(fake_telegram, waiting).split("\n")
    assert re.fullmatch(rf"Same products as a post from Gadget Deals, {PUBLISHED_AT}", lines[0])
    assert lines[1] == "From Deals BD"
    redrawn = fake_telegram.review_summaries()[-1]
    assert redrawn.method == "editMessageText"
    assert buttons(redrawn) == ["Publish now", "Reject"]

    # The note warns; the press still publishes.
    await press(send_update, waiting, "Publish now", presser=OPERATOR_TELEGRAM_ID)
    await run_jobs()
    assert auto_published(fake_telegram) == 2


async def test_two_waiting_copies_have_no_note_until_one_is_decided(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await two_channels(
        log_in, fake_mtproto, fake_telegram, fake_daraz, deals_bd="manual", gadget_deals="manual"
    )
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    # The channel repeating its own post is a copy like any other.
    await fake_mtproto.post(DEALS_BD, deal(11, "Air fryer deal", AIR_FRYER))
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    first, second, third = summaries(fake_telegram)
    assert notes(fake_telegram) == []

    await press(send_update, first, "Reject", presser=OPERATOR_TELEGRAM_ID)
    await run_jobs()

    for copy in (second, third):
        assert re.match(
            r"Same products as a post from Deals BD, rejected at \d\d:\d\d\n",
            text_now(fake_telegram, copy),
        )

    await press(send_update, second, "Publish now", presser=OPERATOR_TELEGRAM_ID)
    await run_jobs()
    assert re.match(
        rf"Same products as a post from Deals BD, {PUBLISHED_AT}\n", text_now(fake_telegram, third)
    )


async def test_hand_forwards_are_never_held_but_a_waiting_one_gets_the_note(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
    app: FastAPI,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)

    # Forwarded by hand (Manual, the default) and left; then picked up.
    await send_update(hand_forward("My pick", AIR_FRYER))
    await run_jobs()
    [forward] = summaries(fake_telegram)
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)

    assert auto_published(fake_telegram) == 1
    [note] = notes(fake_telegram)
    assert re.fullmatch(rf"Same products as a post from Deals BD, {PUBLISHED_AT}", note)
    assert text_now(fake_telegram, forward).startswith(note)
    async with app.state.sessionmaker() as db:
        assert await db.scalar(select(Draft.duplicate)) is False

    # The operator publishes their forward: a later pickup is a Duplicate of it.
    await press(send_update, forward, "Publish now", presser=OPERATOR_TELEGRAM_ID)
    await run_jobs()
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 2
    [note] = notes(fake_telegram)
    assert re.fullmatch(rf"Same products as your forward, {PUBLISHED_AT}", note)

    # Picked up, then forwarded by hand: a deliberate repost, with no note.
    await fake_mtproto.post(DEALS_BD, deal(11, "Kettle deal", KETTLE))
    await deliver(fake_mtproto, send_update, run_jobs)
    await send_update(hand_forward("Kettle again", KETTLE))
    await run_jobs()
    assert auto_published(fake_telegram) == 3
    assert len(notes(fake_telegram)) == 1


async def test_a_hand_forward_on_auto_publishes_a_deal_that_just_went_out(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)
    changed = await portal.http.put(
        "/api/publishing-settings",
        json={"manual_forward_approval_mode": "auto_when_clean"},
        headers={"X-CSRF-Token": portal.csrf_token},
    )
    assert changed.status_code == 200, changed.text
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)

    await send_update(hand_forward("Fryer again", AIR_FRYER))
    await run_jobs()

    assert auto_published(fake_telegram) == 2
    assert summaries(fake_telegram) == []


async def test_a_copy_converting_while_the_waiting_post_is_decided_is_held(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz, deals_bd="manual")
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await fake_mtproto.post(DEALS_BD, deal(11, "Kettle deal", KETTLE))
    await deliver(fake_mtproto, send_update, run_jobs)
    fryer, kettle = summaries(fake_telegram)

    for waiting, label, url in ((fryer, "Publish now", AIR_FRYER), (kettle, "Reject", KETTLE)):

        async def decided_meanwhile(waiting: SentRequest = waiting, label: str = label) -> None:
            await press(send_update, waiting, label, presser=OPERATOR_TELEGRAM_ID)

        # The copy's products are known and it is not a Duplicate: it says "Converting…".
        await fake_mtproto.post(GADGET_DEALS, deal(20 + len(label), "Again!", url))
        fake_telegram.while_next("sendMessage", decided_meanwhile)
        await deliver(fake_mtproto, send_update, run_jobs)

    # Only the press published: neither copy went out by itself.
    assert auto_published(fake_telegram) == 1
    fryer_copy, kettle_copy = notes(fake_telegram)
    assert re.fullmatch(rf"Same products as a post from Deals BD, {PUBLISHED_AT}", fryer_copy)
    assert re.fullmatch(
        r"Same products as a post from Deals BD, rejected at \d\d:\d\d", kettle_copy
    )


async def test_a_summary_sent_a_moment_before_its_draft_is_ready_is_redrawn_too(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
    app: FastAPI,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz, deals_bd="manual")
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await fake_mtproto.post(DEALS_BD, deal(11, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    first, second = summaries(fake_telegram)
    await press(send_update, first, "Reject", presser=OPERATOR_TELEGRAM_ID)

    # The note job reaches the other copy between its summary and its becoming ready.
    async with app.state.sessionmaker() as db:
        waiting = (await db.scalars(select(Draft))).one()
        waiting.status = "converting"
        user_id = waiting.user_id
        mark = await db.scalar(select(RememberedPost.fingerprint).limit(1))
        await db.commit()
        assert mark is not None
        await duplicates.renote(db, app.state.jobs, duplicates.Deal(user_id, mark))
        waiting.status = "ready"
        await db.commit()
    await run_jobs()

    assert text_now(fake_telegram, second).startswith(
        "Same products as a post from Deals BD, rejected at"
    )


async def test_a_rejected_post_still_counts_and_the_note_says_so(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz, deals_bd="manual")
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    [summary] = fake_telegram.review_summaries()
    await press(send_update, summary, "Reject", presser=OPERATOR_TELEGRAM_ID)
    await run_jobs()

    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)

    assert auto_published(fake_telegram) == 0
    [note] = notes(fake_telegram)
    assert re.fullmatch(r"Same products as a post from Deals BD, rejected at \d\d:\d\d", note)


def break_destinations(fake: FakeTelegram, *, broken: bool) -> None:
    for chat_id in DESTINATIONS:
        fake.set_member(chat_id, fake.bot_id, "left" if broken else "administrator")


async def test_a_post_whose_publishing_failed_does_not_count(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)
    break_destinations(fake_telegram, broken=True)
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 0

    break_destinations(fake_telegram, broken=False)
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)

    assert auto_published(fake_telegram) == 1
    assert notes(fake_telegram) == []


async def test_after_a_failed_copy_the_published_post_before_it_still_counts(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    # The copy waits; the operator publishes it, and every channel refuses.
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    [copy] = fake_telegram.review_summaries()
    break_destinations(fake_telegram, broken=True)
    await press(send_update, copy, "Publish now", presser=OPERATOR_TELEGRAM_ID)
    await run_jobs()
    break_destinations(fake_telegram, broken=False)

    await fake_mtproto.post(GADGET_DEALS, deal(21, "Fryer, again", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)

    assert auto_published(fake_telegram) == 1
    # The failed copy's summary shows its result now; the third names the published post.
    [note] = notes(fake_telegram)
    assert re.fullmatch(r"Same products as a post from Deals BD, published at \d\d:\d\d", note)


async def test_a_publishing_that_fails_everywhere_takes_its_note_back(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
    app: FastAPI,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz, deals_bd="manual")
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await fake_mtproto.post(DEALS_BD, deal(11, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    first, second = summaries(fake_telegram)

    break_destinations(fake_telegram, broken=True)
    await press(send_update, first, "Publish now", presser=OPERATOR_TELEGRAM_ID)
    await run_jobs()

    # No reader saw it: the note is gone, and the copy still waits with its buttons.
    assert auto_published(fake_telegram) == 0
    assert notes(fake_telegram) == []
    assert buttons(fake_telegram.review_summaries()[-1]) == ["Publish now", "Reject"]
    async with app.state.sessionmaker() as db:
        [waiting] = await db.scalars(select(Draft))
        assert (waiting.status, waiting.duplicate, waiting.review_note) == ("ready", False, None)

    # The next copy runs as a first one.
    break_destinations(fake_telegram, broken=False)
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 1
    assert text_now(fake_telegram, second).startswith(
        "Same products as a post from Gadget Deals, published at"
    )


async def test_a_post_with_no_product_is_compared_on_its_pages_and_shops(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)

    # The same campaign pages and shop again, 17 minutes later in other words.
    await fake_mtproto.post(DEALS_BD, deal(10, "12.12 is live", SALE, STORE))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Don't miss 12.12!", STORE, SALE))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 1
    assert len(notes(fake_telegram)) == 1

    # The sets must be equal: the page alone, and the shop alone, are other posts.
    await fake_mtproto.post(DEALS_BD, deal(11, "12.12 vouchers", SALE))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(DEALS_BD, deal(12, "Walton week", STORE))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 3

    # And each of those is held when it comes again.
    await fake_mtproto.post(GADGET_DEALS, deal(21, "Vouchers!", SALE))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(GADGET_DEALS, deal(22, "Walton week!", STORE))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 3
    assert len(notes(fake_telegram)) == 3


async def test_a_page_or_shop_beside_a_product_changes_nothing(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)

    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    # The same product with a page and a shop is the same deal.
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer, in 12.12", AIR_FRYER, SALE, STORE))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 1
    assert len(notes(fake_telegram)) == 1

    # The page and shop without the product are not, nor is another product with them.
    await fake_mtproto.post(DEALS_BD, deal(11, "12.12 is live", SALE, STORE))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(DEALS_BD, deal(12, "Kettle, in 12.12", KETTLE, SALE, STORE))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 3
    assert len(notes(fake_telegram)) == 1


async def test_posts_with_nothing_to_compare_are_never_duplicates_and_unresolved_links_are_ignored(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
    app: FastAPI,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)

    # A search page names no product, page or shop: nothing to compare, nothing remembered.
    await fake_mtproto.post(DEALS_BD, deal(10, "Kettles", SEARCH))
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Kettles!", SEARCH))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 2
    async with app.state.sessionmaker() as db:
        assert await db.scalar(select(func.count()).select_from(RememberedPost)) == 0

    # A product beside the search page is compared on the product.
    await fake_mtproto.post(DEALS_BD, deal(11, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(GADGET_DEALS, deal(21, "Fryer, and kettles", AIR_FRYER, SEARCH))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 3
    assert len(notes(fake_telegram)) == 1


async def test_of_two_copies_about_to_auto_publish_exactly_one_takes_the_deal(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    app: FastAPI,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer!", AIR_FRYER))
    # Both are drafts, and no job has worked on either.
    for forward in fake_mtproto.undelivered():
        for update in fake_mtproto.bot_updates(forward):
            await send_update(update)
    links = [
        LinkResult(Location(LocationKind.TEXT), AIR_FRYER, LinkStatus.PENDING, product_key="p:1")
    ]
    sessionmaker = app.state.sessionmaker

    async with sessionmaker() as one, sessionmaker() as other:
        first_id, second_id = await one.scalars(select(Draft.id).order_by(Draft.created_at))
        # Their links are processed: both wait, so neither is a Duplicate yet.
        for draft_id in (first_id, second_id):
            arrived = await one.get(Draft, draft_id, with_for_update=True)
            await duplicates.spot(one, arrived, links)
            assert not arrived.duplicate
            await one.commit()

        first = await one.get(Draft, first_id, with_for_update=True)
        assert not await duplicates.already_decided(one, first)
        await duplicates.take(one, first)

        async def the_other_draft() -> tuple[bool, str | None]:
            second = await other.get(Draft, second_id, with_for_update=True)
            held = await duplicates.already_decided(other, second)
            await other.commit()
            return held, second.review_note

        # The first has taken the deal, not yet committed: the second waits.
        meanwhile = asyncio.ensure_future(the_other_draft())
        await asyncio.sleep(0.3)
        assert not meanwhile.done()
        await one.commit()
        assert await meanwhile == (
            True,
            "Same products as a post from Deals BD, being published now",
        )


async def test_past_the_window_a_copy_is_not_a_duplicate(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
    app: FastAPI,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)

    await hours_pass(app, 23)
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Kettle deal", KETTLE))
    await fake_mtproto.post(DEALS_BD, deal(11, "Kettle deal", KETTLE))
    await deliver(fake_mtproto, send_update, run_jobs)
    await hours_pass(app, 2)
    await fake_mtproto.post(GADGET_DEALS, deal(21, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)

    # The fryer came back after 25 hours; the kettle's copy came at once.
    assert auto_published(fake_telegram) == 3
    [note] = notes(fake_telegram)
    assert "from Gadget Deals" in note


async def test_the_window_runs_from_the_decision_and_only_a_decided_copy_restarts_it(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
    app: FastAPI,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz, deals_bd="manual")
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    [waiting] = summaries(fake_telegram)

    # Published 29 hours after it arrived; a copy an hour later is held.
    await hours_pass(app, 29)
    await press(send_update, waiting, "Publish now", presser=OPERATOR_TELEGRAM_ID)
    await run_jobs()
    await hours_pass(app, 1)
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 1
    [_, held] = summaries(fake_telegram)
    assert re.match(
        rf"Same products as a post from Deals BD, {PUBLISHED_AT}\n", held.payload["text"]
    )

    # The held copy is ignored, so it doesn't extend the window: 25 hours after the
    # decision the deal is free again.
    await hours_pass(app, 24)
    await fake_mtproto.post(GADGET_DEALS, deal(21, "Fryer, last call", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 2

    # That one was decided: 20 hours later a copy is held again.
    await hours_pass(app, 20)
    await fake_mtproto.post(GADGET_DEALS, deal(22, "Fryer, really the last", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 2
    assert len(summaries(fake_telegram)) == 3


async def test_the_auto_publish_limit_note_stays_under_the_duplicate_note(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz, deals_bd="manual")
    limited = await portal.http.put(
        "/api/publishing-settings",
        json={"auto_publish_limit": 1},
        headers={"X-CSRF-Token": portal.csrf_token},
    )
    assert limited.status_code == 200, limited.text
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Kettle deal", KETTLE))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(GADGET_DEALS, deal(21, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    [over_the_limit] = summaries(fake_telegram)
    assert over_the_limit.payload["text"].startswith("Auto-publish limit reached (1/h)\n")

    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    await press(
        send_update, summaries(fake_telegram)[1], "Publish now", presser=OPERATOR_TELEGRAM_ID
    )
    await run_jobs()

    lines = text_now(fake_telegram, over_the_limit).split("\n")
    assert re.fullmatch(rf"Same products as a post from Deals BD, {PUBLISHED_AT}", lines[0])
    assert lines[1:3] == ["Auto-publish limit reached (1/h)", "From Gadget Deals"]


async def test_the_operator_sets_the_window_in_hours(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
    app: FastAPI,
) -> None:
    portal = await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)
    assert (await set_window(portal, 1)).json()["duplicate_window_hours"] == 1
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)

    await hours_pass(app, 2)
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)

    assert auto_published(fake_telegram) == 2
    assert notes(fake_telegram) == []


async def test_with_the_window_off_nothing_is_checked_but_posts_are_still_remembered(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)
    assert (await set_window(portal, None)).json()["duplicate_window_hours"] is None
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 2
    assert notes(fake_telegram) == []

    # Switched on: a copy of a post that arrived while it was off is a Duplicate.
    await set_window(portal, 24)
    await fake_mtproto.post(GADGET_DEALS, deal(21, "Fryer, again", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    assert auto_published(fake_telegram) == 2
    assert len(notes(fake_telegram)) == 1


async def test_changing_the_window_leaves_a_waiting_duplicate_as_it_is(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)

    await set_window(portal, None)
    await run_jobs()

    assert auto_published(fake_telegram) == 1
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].startswith("Same products as")
    assert buttons(summary) == ["Publish now", "Reject"]


async def test_the_window_defaults_to_24_hours_and_takes_1_to_168_or_off(log_in: LogIn) -> None:
    portal = await log_in(OPERATOR_TELEGRAM_ID)

    settings = (await portal.http.get("/api/publishing-settings")).json()
    assert settings["duplicate_window_hours"] == 24

    assert (await set_window(portal, 0)).status_code == 422
    assert (await set_window(portal, 169)).status_code == 422
    assert (await set_window(portal, 168)).json()["duplicate_window_hours"] == 168
    # Another setting saved without it: the window is unchanged.
    other = await portal.http.put(
        "/api/publishing-settings",
        json={"catch_up_minutes": 45},
        headers={"X-CSRF-Token": portal.csrf_token},
    )
    assert other.json()["duplicate_window_hours"] == 168


async def test_a_duplicate_takes_no_slot_of_the_auto_publish_limit(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)
    limited = await portal.http.put(
        "/api/publishing-settings",
        json={"auto_publish_limit": 2},
        headers={"X-CSRF-Token": portal.csrf_token},
    )
    assert limited.status_code == 200, limited.text

    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(GADGET_DEALS, deal(20, "Fryer!", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    await fake_mtproto.post(GADGET_DEALS, deal(21, "Kettle deal", KETTLE))
    await deliver(fake_mtproto, send_update, run_jobs)

    assert auto_published(fake_telegram) == 2
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].startswith("Same products as")


@pytest.mark.settings(telegram_bot_username="helper_test_bot", duplicate_memory_keep_seconds=1)
async def test_the_tick_forgets_posts_older_than_any_window(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
    client: httpx.AsyncClient,
    app: FastAPI,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz)
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    await asyncio.sleep(1.1)
    await fake_mtproto.post(DEALS_BD, deal(11, "Kettle deal", KETTLE))
    await deliver(fake_mtproto, send_update, run_jobs)

    ticked = await client.post("/tick", headers={"X-Tick-Secret": TICK_SECRET})

    assert ticked.status_code == 200
    async with app.state.sessionmaker() as db:
        assert await db.scalar(select(func.count()).select_from(RememberedPost)) == 1


@pytest.mark.settings(telegram_bot_username="helper_test_bot", duplicate_memory_keep_seconds=1)
async def test_the_tick_keeps_a_waiting_post_and_one_decided_long_after_it_arrived(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
    client: httpx.AsyncClient,
    app: FastAPI,
) -> None:
    await two_channels(log_in, fake_mtproto, fake_telegram, fake_daraz, deals_bd="manual")
    await fake_mtproto.post(DEALS_BD, deal(10, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    [waiting] = summaries(fake_telegram)
    await asyncio.sleep(1.1)

    async def remembered() -> int:
        ticked = await client.post("/tick", headers={"X-Tick-Secret": TICK_SECRET})
        assert ticked.status_code == 200
        async with app.state.sessionmaker() as db:
            return await db.scalar(select(func.count()).select_from(RememberedPost)) or 0

    # Its draft still waits: its decision has to find it.
    assert await remembered() == 1
    await press(send_update, waiting, "Reject", presser=OPERATOR_TELEGRAM_ID)
    await run_jobs()
    # Old, but decided just now.
    assert await remembered() == 1
    await asyncio.sleep(1.1)
    assert await remembered() == 0
