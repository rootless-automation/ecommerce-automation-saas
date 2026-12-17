"""Daraz link detection and cleaning (ticket 07): the review summary lists the Daraz links
found in a forwarded post and its other links; links back to the source channel are
removed. The operator here has no Daraz connection, so Daraz links are not converted:
they fail, and are shown with their clean URLs."""

from typing import Any

import pytest

from tests.conftest import LogIn, Webhook
from tests.fake_telegram import FakeTelegram, SentRequest
from tests.fake_web import FakeWeb
from tests.review_helpers import CHANNELS, operator_with_channels, press
from tests.updates import entity, forwarded_post


def summary_lines(summary: SentRequest) -> list[str]:
    text: str = summary.payload["text"]
    return text.split("\n")


async def forward(
    send_update: Webhook, run_jobs: Any, fake: FakeTelegram, update: dict[str, Any]
) -> SentRequest:
    await send_update(update)
    await run_jobs()
    [summary] = fake.review_summaries()
    return summary


EARBUDS = "https://www.daraz.com.bd/products/earbuds-i401234567-s1800000001.html?spm=a2a0e.x"
EARBUDS_CLEAN = "https://www.daraz.com.bd/products/earbuds-i401234567-s1800000001.html"
FAN = "https://www.daraz.com.bd/products/walton-fan-i210987654.html"
WATCH = "https://www.daraz.com.bd/products/smart-watch-i366666666.html?laz_trackid=someone"
WATCH_CLEAN = "https://www.daraz.com.bd/products/smart-watch-i366666666.html"

NOT_CONNECTED = "Daraz isn't connected. Paste your cookies in the portal."
NO_DARAZ = "ℹ No Daraz or Cartup links found — publishing earns nothing"


def failed(count: int) -> str:
    return f"⚠ {count} of {count} link{'s' if count > 1 else ''} failed: {NOT_CONNECTED}"


async def test_daraz_links_in_text_behind_text_and_in_buttons_are_listed(
    operator: int, send_update: Webhook, run_jobs: Any, fake_telegram: FakeTelegram
) -> None:
    text = f"🔥 Earbuds {EARBUDS}\n⚡ Fan: grab it here\n✅ 50% off!"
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

    summary = await forward(send_update, run_jobs, fake_telegram, update)

    assert summary_lines(summary)[:5] == [
        "Daraz ×3",
        failed(3),
        "• daraz:401234567:1800000001 ✗",
        "• daraz:210987654 ✗",
        "• daraz:366666666 ✗",
    ]
    # Not converted, but cleaned: no tracking or other affiliate's code is left.
    cleaned = text.replace(EARBUDS, EARBUDS_CLEAN)
    [preview] = fake_telegram.posts("sendMessage")
    assert preview["text"] == cleaned
    assert preview["entities"] == [
        entity("url", cleaned, EARBUDS_CLEAN),
        entity("text_link", cleaned, "grab it here", url=FAN),
        entity("bold", cleaned, "50% off!"),
    ]
    assert preview["reply_markup"] == {
        "inline_keyboard": [[{"text": "Buy watch", "url": WATCH_CLEAN}]]
    }


SOURCE = {
    "type": "channel",
    "chat": {
        "id": -1001234567890,
        "type": "channel",
        "title": "Deals Master",
        "username": "deals_master",
    },
    "message_id": 77,
    "date": 1764230000,
}


async def test_links_and_mentions_of_the_source_channel_are_removed(
    log_in: LogIn, send_update: Webhook, run_jobs: Any, fake_telegram: FakeTelegram
) -> None:
    operator = (await operator_with_channels(log_in, fake_telegram)).telegram_user_id
    text = (
        "Fan: grab it here\n"
        "More deals: https://t.me/deals_master\n"
        "Join @Deals_Master for more!\n"
        "https://t.me/c/1234567890/77\n"
        "Channel: follow us, or try another shop"
    )
    update = forwarded_post(
        operator,
        text=text,
        entities=[
            entity("text_link", text, "grab it here", url=FAN),
            entity("url", text, "https://t.me/deals_master"),
            entity("mention", text, "@Deals_Master"),
            entity("url", text, "https://t.me/c/1234567890/77"),
            entity("bold", text, "Channel"),
            entity("text_link", text, "follow us", url="https://telegram.me/deals_master/12"),
            entity("text_link", text, "another shop", url="https://othershop.example/item/9"),
        ],
        reply_markup={
            "inline_keyboard": [
                [{"text": "Buy", "url": FAN}],
                [{"text": "More deals", "url": "https://t.me/deals_master"}],
            ]
        },
        forward_origin=SOURCE,
    )

    summary = await forward(send_update, run_jobs, fake_telegram, update)
    await press(send_update, summary, "Publish anyway", presser=operator)
    await run_jobs()

    # A line with nothing else linked goes whole; beside a link that stays, a link behind
    # text loses only its link.
    expected_text = "Fan: grab it here\nChannel: follow us, or try another shop"
    expected = {
        "text": expected_text,
        "entities": [
            entity("text_link", expected_text, "grab it here", url=FAN),
            entity("bold", expected_text, "Channel"),
            entity(
                "text_link", expected_text, "another shop", url="https://othershop.example/item/9"
            ),
        ],
        "reply_markup": {"inline_keyboard": [[{"text": "Buy", "url": FAN}]]},
    }
    [preview, *published] = fake_telegram.posts("sendMessage")
    sent = [{k: post.get(k) for k in expected} for post in [preview, *published]]
    assert sent == [expected] * (1 + len(CHANNELS))
    assert summary_lines(summary)[:4] == [
        "Daraz ×2",
        failed(2),
        "• daraz:210987654 ✗",
        "• daraz:210987654 ✗",
    ]
    assert "Removed 5 links to the source channel." in summary_lines(summary)


async def test_other_links_are_kept_and_listed(
    operator: int, send_update: Webhook, run_jobs: Any, fake_telegram: FakeTelegram
) -> None:
    text = f"Also at another shop: https://othershop.example/item/9\n{FAN}"
    update = forwarded_post(
        operator,
        text=text,
        entities=[
            entity("url", text, "https://othershop.example/item/9"),
            entity("url", text, FAN),
        ],
        reply_markup={
            "inline_keyboard": [[{"text": "Friends", "url": "https://friends.example/deals"}]]
        },
        forward_origin=SOURCE,
    )

    summary = await forward(send_update, run_jobs, fake_telegram, update)

    assert summary_lines(summary)[:6] == [
        "Daraz ×1",
        failed(1),
        "• daraz:210987654 ✗",
        "Other links: 2",
        "• https://othershop.example/item/9",
        "• https://friends.example/deals",
    ]
    [preview] = fake_telegram.posts("sendMessage")
    assert (preview["text"], preview["entities"], preview["reply_markup"]) == (
        text,
        update["message"]["entities"],
        update["message"]["reply_markup"],
    )


async def test_a_daraz_short_link_is_expanded_to_its_product(
    operator: int,
    send_update: Webhook,
    run_jobs: Any,
    fake_telegram: FakeTelegram,
    fake_web: FakeWeb,
) -> None:
    fake_web.redirect("https://s.daraz.com.bd/s.ZK4Ab", WATCH, status=301)
    text = "Watch: https://s.daraz.com.bd/s.ZK4Ab"
    update = forwarded_post(
        operator, text=text, entities=[entity("url", text, "https://s.daraz.com.bd/s.ZK4Ab")]
    )

    summary = await forward(send_update, run_jobs, fake_telegram, update)

    assert summary_lines(summary)[:3] == ["Daraz ×1", failed(1), "• daraz:366666666 ✗"]
    # The short link gives way to its product's clean URL.
    [preview] = fake_telegram.posts("sendMessage")
    assert preview["text"] == "Watch: " + WATCH_CLEAN


async def test_shorteners_are_followed_through_redirects_and_page_refreshes(
    operator: int,
    send_update: Webhook,
    run_jobs: Any,
    fake_telegram: FakeTelegram,
    fake_web: FakeWeb,
) -> None:
    fake_web.redirect("https://bit.ly/3deal", "https://c.daraz.com.bd/t/c.YyAbC")
    fake_web.page(
        "https://c.daraz.com.bd/t/c.YyAbC",
        '<html><head><meta content="0; URL=\'/s.Yq9Lm\'" http-equiv="Refresh"></head></html>',
    )
    fake_web.redirect("https://c.daraz.com.bd/s.Yq9Lm", "https://s.daraz.com.bd/s.Yq9Lm")
    escaped = EARBUDS.replace("&", "&amp;")
    fake_web.page(
        "https://s.daraz.com.bd/s.Yq9Lm",
        f"<html><script>window.location.href = '{escaped}';</script></html>",
    )
    update = forwarded_post(
        operator,
        text="Deal",
        reply_markup={"inline_keyboard": [[{"text": "Buy", "url": "https://bit.ly/3deal"}]]},
    )

    summary = await forward(send_update, run_jobs, fake_telegram, update)

    assert summary_lines(summary)[:3] == [
        "Daraz ×1",
        failed(1),
        "• daraz:401234567:1800000001 ✗",
    ]
    # The product page itself is not fetched: its URL names the product.
    assert fake_web.requested == [
        "https://bit.ly/3deal",
        "https://c.daraz.com.bd/t/c.YyAbC",
        "https://c.daraz.com.bd/s.Yq9Lm",
        "https://s.daraz.com.bd/s.Yq9Lm",
    ]


async def test_expansion_gives_up_after_ten_redirects(
    operator: int,
    send_update: Webhook,
    run_jobs: Any,
    fake_telegram: FakeTelegram,
    fake_web: FakeWeb,
) -> None:
    fake_web.redirect("https://s.daraz.com.bd/s.loop", "https://s.daraz.com.bd/s.pool")
    fake_web.redirect("https://s.daraz.com.bd/s.pool", "https://s.daraz.com.bd/s.loop")
    fake_web.time_out("https://s.daraz.com.bd/s.slow")
    text = "One https://s.daraz.com.bd/s.loop\nTwo https://s.daraz.com.bd/s.slow"
    update = forwarded_post(
        operator,
        text=text,
        entities=[
            entity("url", text, "https://s.daraz.com.bd/s.loop"),
            entity("url", text, "https://s.daraz.com.bd/s.slow"),
        ],
    )

    summary = await forward(send_update, run_jobs, fake_telegram, update)

    assert summary_lines(summary)[:3] == [
        "Daraz ×2",
        "• https://s.daraz.com.bd/s.loop (could not expand: too many redirects)",
        "• https://s.daraz.com.bd/s.slow (could not expand: timed out)",
    ]
    # The first request and ten redirects.
    loop = [u for u in fake_web.requested if u.endswith(("s.loop", "s.pool"))]
    assert len(loop) == 11


@pytest.mark.settings(link_expansion_timeout_seconds=0.5)
async def test_expansion_gives_up_when_all_its_redirects_take_too_long(
    operator: int,
    send_update: Webhook,
    run_jobs: Any,
    fake_telegram: FakeTelegram,
    fake_web: FakeWeb,
) -> None:
    # Each answer comes in time; together they take longer than the timeout.
    for hop in range(5):
        fake_web.redirect(f"https://bit.ly/hop{hop}", f"https://bit.ly/hop{hop + 1}", delay=0.2)
    update = forwarded_post(
        operator,
        text="Deal",
        reply_markup={"inline_keyboard": [[{"text": "Buy", "url": "https://bit.ly/hop0"}]]},
    )

    summary = await forward(send_update, run_jobs, fake_telegram, update)

    assert summary_lines(summary)[:3] == [
        NO_DARAZ,
        "Other links: 1",
        "• https://bit.ly/hop0",
    ]
    assert len(fake_web.requested) == 3


async def test_a_page_that_only_mentions_a_location_is_not_followed(
    operator: int,
    send_update: Webhook,
    run_jobs: Any,
    fake_telegram: FakeTelegram,
    fake_web: FakeWeb,
) -> None:
    fake_web.page(
        "https://othershop.example/item/9",
        '<div data-location="Dhaka">In stock</div>'
        "<script>function go() { relocation = 'x'; }</script>",
    )
    update = forwarded_post(
        operator,
        text="Deal",
        reply_markup={
            "inline_keyboard": [[{"text": "Shop", "url": "https://othershop.example/item/9"}]]
        },
    )

    summary = await forward(send_update, run_jobs, fake_telegram, update)

    assert summary_lines(summary)[:3] == [
        NO_DARAZ,
        "Other links: 1",
        "• https://othershop.example/item/9",
    ]
    assert fake_web.requested == ["https://othershop.example/item/9"]


async def test_a_malformed_link_is_kept_as_an_other_link(
    operator: int, send_update: Webhook, run_jobs: Any, fake_telegram: FakeTelegram
) -> None:
    text = "Odd link and odder link"
    update = forwarded_post(
        operator,
        text=text,
        entities=[
            entity("text_link", text, "Odd link", url="http://[bad/x"),
            entity("text_link", text, "odder link", url="http://exa mple.com/x"),
        ],
    )

    summary = await forward(send_update, run_jobs, fake_telegram, update)

    assert summary_lines(summary)[:4] == [
        NO_DARAZ,
        "Other links: 2",
        "• http://[bad/x",
        "• http://exa mple.com/x",
    ]


def test_a_draft_stored_before_the_rename_keeps_its_source_channel() -> None:
    from app.telegram.updates import ForwardedContent, SourceChannel

    stored = {
        "text": "Deal",
        "entities": [],
        "media": [],
        "buttons": [],
        "master_channel": {"chat_id": -1001234567890, "username": "deals_master"},
    }

    content = ForwardedContent.from_json(stored)

    assert content.source_channel == SourceChannel(-1001234567890, "deals_master")
    assert "source_channel" in content.to_json()
