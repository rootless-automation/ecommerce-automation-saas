"""Social links (`.scratch/social-links/` ticket 01, the term in CONTEXT.md): a link to
WhatsApp or YouTube is taken out of every post, with its line when no other link is on
it. It does not stop a draft from auto-publishing."""

from typing import Any

import pytest

from tests.conftest import OPERATOR_TELEGRAM_ID, LogIn, RunJobs, Webhook, master_channel_of
from tests.fake_daraz import FakeDaraz
from tests.fake_mtproto import FakeMtproto, FakePost
from tests.fake_telegram import FakeTelegram, SentRequest
from tests.fake_web import FakeWeb
from tests.test_auto_publish import DESTINATIONS, auto_listening
from tests.test_listened_posts import DEALS_BD, deliver
from tests.updates import entity, forwarded_post

pytestmark = pytest.mark.settings(telegram_bot_username="helper_test_bot")

MASTER = master_channel_of(OPERATOR_TELEGRAM_ID)
# A product without tracking: without a Daraz connection it fails, and is published as it is.
FAN = "https://www.daraz.com.bd/products/walton-fan-i210987654.html"
WHATSAPP = "https://chat.whatsapp.com/AbC123"
YOUTUBE = "https://youtube.com/@dealsbd"


def urls(text: str, *links: str) -> list[dict[str, Any]]:
    return [entity("url", text, link) for link in links]


async def forward(
    send_update: Webhook,
    run_jobs: RunJobs,
    fake: FakeTelegram,
    text: str,
    entities: list[dict[str, Any]],
    reply_markup: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], SentRequest]:
    """Forward a post by hand: its preview in the master channel, and its summary."""
    await send_update(
        forwarded_post(
            OPERATOR_TELEGRAM_ID, text=text, entities=entities, reply_markup=reply_markup
        )
    )
    await run_jobs()
    [preview] = [p for p in fake.posts("sendMessage") if p["chat_id"] == MASTER]
    [summary] = fake.review_summaries()
    return preview, summary


def lines(summary: SentRequest) -> list[str]:
    text: str = summary.payload["text"]
    return text.split("\n")


async def test_promotion_lines_with_a_social_link_are_removed_whole(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = (
        f"🔥 Fan 999৳ 👉 {FAN}\n"
        f"📢 Join our WhatsApp group: {WHATSAPP}\n"
        f"▶️ Subscribe: {YOUTUBE}\n"
        "✅ Limited stock"
    )
    entities = [*urls(text, FAN, WHATSAPP, YOUTUBE), entity("bold", text, "Limited stock")]

    preview, summary = await forward(send_update, run_jobs, fake_telegram, text, entities)

    expected = f"🔥 Fan 999৳ 👉 {FAN}\n✅ Limited stock"
    assert preview["text"] == expected
    assert preview["entities"] == [
        entity("url", expected, FAN),
        entity("bold", expected, "Limited stock"),
    ]
    assert "Removed 2 WhatsApp or YouTube links." in lines(summary)


async def test_a_social_link_beside_another_link_leaves_the_rest_of_its_line(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = f"Buy: {FAN} | Video: {YOUTUBE}"

    preview, summary = await forward(
        send_update, run_jobs, fake_telegram, text, urls(text, FAN, YOUTUBE)
    )

    assert preview["text"] == f"Buy: {FAN} | Video:"
    assert "Removed 1 WhatsApp or YouTube link." in lines(summary)


async def test_a_social_link_behind_text_takes_its_line_only_when_nothing_else_is_linked(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = "Fan deal\nJoin our WhatsApp\nBuy here or watch the review"
    entities = [
        entity("text_link", text, "Join our WhatsApp", url=WHATSAPP),
        entity("text_link", text, "Buy here", url=FAN),
        entity("text_link", text, "watch the review", url=YOUTUBE),
    ]

    preview, _ = await forward(send_update, run_jobs, fake_telegram, text, entities)

    # Its own line is gone; beside a product link it keeps its text, without the link.
    expected = "Fan deal\nBuy here or watch the review"
    assert preview["text"] == expected
    assert preview["entities"] == [entity("text_link", expected, "Buy here", url=FAN)]


async def test_two_social_links_on_one_line_remove_it_once(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = f"Deal: {FAN}\nFollow us: {WHATSAPP} {YOUTUBE}\nThanks"

    preview, _ = await forward(
        send_update, run_jobs, fake_telegram, text, urls(text, FAN, WHATSAPP, YOUTUBE)
    )

    assert preview["text"] == f"Deal: {FAN}\nThanks"


async def test_a_social_link_on_the_last_line_takes_the_line_break_before_it(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = f"Deal: {FAN}\nWhatsApp: {WHATSAPP}"

    preview, _ = await forward(
        send_update, run_jobs, fake_telegram, text, urls(text, FAN, WHATSAPP)
    )

    assert preview["text"] == f"Deal: {FAN}"


async def test_a_social_link_button_is_dropped(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = f"Deal: {FAN}"

    preview, summary = await forward(
        send_update,
        run_jobs,
        fake_telegram,
        text,
        urls(text, FAN),
        reply_markup={
            "inline_keyboard": [[{"text": "Buy", "url": FAN}, {"text": "Video", "url": YOUTUBE}]]
        },
    )

    assert preview["reply_markup"] == {"inline_keyboard": [[{"text": "Buy", "url": FAN}]]}
    assert "Removed 1 WhatsApp or YouTube link." in lines(summary)


@pytest.mark.parametrize(
    "link",
    [
        "https://wa.me/8801700000000",
        "https://chat.whatsapp.com/AbC123",
        "https://whatsapp.com/channel/0029Va",
        "https://www.whatsapp.com/channel/0029Va",
        "https://api.whatsapp.com/send?phone=8801700000000",
        "https://youtube.com/@dealsbd",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtu.be/dQw4w9WgXcQ",
        "youtu.be/dQw4w9WgXcQ",
    ],
)
async def test_every_whatsapp_and_youtube_address_is_a_social_link_known_without_fetching(
    operator: int,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_web: FakeWeb,
    link: str,
) -> None:
    text = f"Deal: {FAN}\nMore: {link}"

    preview, summary = await forward(
        send_update, run_jobs, fake_telegram, text, urls(text, FAN, link)
    )

    assert preview["text"] == f"Deal: {FAN}"
    assert "Removed 1 WhatsApp or YouTube link." in lines(summary)
    assert fake_web.requested == []


@pytest.mark.parametrize(
    "link", ["https://whatsapp.com.example.net/join", "https://notyoutube.com/watch"]
)
async def test_lookalike_hosts_are_other_links(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram, link: str
) -> None:
    text = f"Deal: {FAN}\nMore: {link}"

    preview, summary = await forward(
        send_update, run_jobs, fake_telegram, text, urls(text, FAN, link)
    )

    assert preview["text"] == text
    assert "Other links: 1" in lines(summary)


async def test_a_short_link_that_leads_to_youtube_is_removed(
    operator: int,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_web: FakeWeb,
) -> None:
    short = "https://bit.ly/3vidEo"
    fake_web.redirect(short, "https://youtu.be/dQw4w9WgXcQ")
    text = f"Deal: {FAN}\nReview: {short}"

    preview, summary = await forward(
        send_update, run_jobs, fake_telegram, text, urls(text, FAN, short)
    )

    assert preview["text"] == f"Deal: {FAN}"
    assert "Removed 1 WhatsApp or YouTube link." in lines(summary)


async def test_a_short_link_that_cannot_be_expanded_is_not_removed(
    operator: int,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_web: FakeWeb,
) -> None:
    short = "https://bit.ly/3vidEo"
    fake_web.time_out(short)
    text = f"Deal: {FAN}\nReview: {short}"

    preview, _ = await forward(send_update, run_jobs, fake_telegram, text, urls(text, FAN, short))

    assert preview["text"] == text


async def test_a_draft_without_its_social_links_still_auto_publishes(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await auto_listening(log_in, fake_mtproto, fake_telegram, fake_daraz)
    text = f"Fan deal {FAN}\nJoin our WhatsApp: {WHATSAPP}"

    await fake_mtproto.post(DEALS_BD, FakePost(10, text=text, entities=urls(text, FAN, WHATSAPP)))
    await deliver(fake_mtproto, send_update, run_jobs)

    published = [p for p in fake_telegram.posts("sendMessage") if p["chat_id"] in DESTINATIONS]
    assert len(published) == len(DESTINATIONS)
    assert all(WHATSAPP not in p["text"] and "Join our" not in p["text"] for p in published)
    assert fake_telegram.review_summaries() == []
