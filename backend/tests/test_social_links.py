"""Social links (`.scratch/social-links/` tickets 01 to 03, the term in CONTEXT.md): a
link to WhatsApp, YouTube, Facebook, Messenger, Instagram, TikTok or Telegram, an @mention
or an email address is taken out of every post, with its line when no other link is on
it. It does not stop a draft from auto-publishing."""

import asyncio
from typing import Any

import pytest

from app.config import Settings
from tests.conftest import OPERATOR_TELEGRAM_ID, LogIn, RunJobs, Webhook, master_channel_of
from tests.fake_daraz import FakeDaraz
from tests.fake_mtproto import FakeMtproto, FakePost
from tests.fake_telegram import FakeTelegram, SentRequest
from tests.fake_web import FakeWeb
from tests.test_auto_publish import DESTINATIONS, auto_listening, results
from tests.test_listened_posts import DEALS_BD, deliver
from tests.updates import entity, forwarded_album, forwarded_post

pytestmark = pytest.mark.settings(telegram_bot_username="helper_test_bot")
ALBUM_QUIET = 0.3


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"album_quiet_seconds": ALBUM_QUIET})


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
    assert "Removed 2 social media links." in lines(summary)


async def test_a_social_link_beside_another_link_leaves_the_rest_of_its_line(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = f"Buy: {FAN} | Video: {YOUTUBE}"

    preview, summary = await forward(
        send_update, run_jobs, fake_telegram, text, urls(text, FAN, YOUTUBE)
    )

    assert preview["text"] == f"Buy: {FAN} | Video:"
    assert "Removed 1 social media link." in lines(summary)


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
    assert "Removed 1 social media link." in lines(summary)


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
        "https://facebook.com/dealsbd",
        "https://www.facebook.com/dealsbd/videos/123456789",
        "https://m.facebook.com/groups/dealsbd",
        "https://web.facebook.com/dealsbd",
        "https://fb.com/dealsbd",
        "https://fb.watch/abC123dEf/",
        "https://fb.me/dealsbd",
        "https://m.me/dealsbd",
        "https://www.messenger.com/t/dealsbd",
        "https://instagram.com/dealsbd",
        "https://www.instagram.com/reel/C1a2B3c4D5e/",
        "https://instagr.am/p/C1a2B3c4D5e/",
        "https://ig.me/m/dealsbd",
        "https://www.tiktok.com/@dealsbd/video/7300000000000000000",
        "https://vm.tiktok.com/ZSabc123/",
        "https://vt.tiktok.com/ZSabc123/",
        "tiktok.com/@dealsbd",
        "https://t.me/+wz9P_iGoxNAwYjc9",
        "https://t.me/joinchat/AbCdEf123",
        "https://t.me/dealsbd",
        "https://t.me/dealsbd/12",
        "https://t.me/dealsbd_bot?start=x",
        "t.me/dealsbd",
        "https://telegram.me/dealsbd",
        "https://telegram.dog/dealsbd",
        "tg://resolve?domain=dealsbd",
    ],
)
async def test_every_social_media_address_is_a_social_link_known_without_fetching(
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
    assert "Removed 1 social media link." in lines(summary)
    assert fake_web.requested == []


@pytest.mark.parametrize(
    "link",
    [
        "https://whatsapp.com.example.net/join",
        "https://notyoutube.com/watch",
        "https://facebook.com.example.net/dealsbd",
        "https://notfacebook.com/dealsbd",
        "https://mytiktok.com/@dealsbd",
        "https://t.me.example.net/dealsbd",
    ],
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


async def test_a_link_behind_bengali_text_to_facebook_takes_its_line(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = f"🔥 Fan 999৳ 👉 {FAN}\nভিডিও দেখুন\n✅ স্টক সীমিত"
    entities = [
        *urls(text, FAN),
        entity("text_link", text, "ভিডিও দেখুন", url="https://fb.watch/abC123dEf/"),
    ]

    preview, summary = await forward(send_update, run_jobs, fake_telegram, text, entities)

    expected = f"🔥 Fan 999৳ 👉 {FAN}\n✅ স্টক সীমিত"
    assert preview["text"] == expected
    assert preview["entities"] == [entity("url", expected, FAN)]
    assert "Removed 1 social media link." in lines(summary)


async def test_a_link_behind_bengali_text_beside_a_product_loses_only_its_link(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = "কিনুন এখানে | ভিডিও দেখুন"
    entities = [
        entity("text_link", text, "কিনুন এখানে", url=FAN),
        entity("text_link", text, "ভিডিও দেখুন", url="https://www.tiktok.com/@dealsbd/video/1"),
    ]

    preview, _ = await forward(send_update, run_jobs, fake_telegram, text, entities)

    assert preview["text"] == text
    assert preview["entities"] == [entity("text_link", text, "কিনুন এখানে", url=FAN)]


async def test_facebooks_link_wrapper_is_followed_to_a_product(
    operator: int,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_web: FakeWeb,
) -> None:
    wrapped = "https://l.facebook.com/l.php?u=x"
    fake_web.redirect(wrapped, FAN)
    text = f"Deal: {wrapped}"

    preview, summary = await forward(
        send_update, run_jobs, fake_telegram, text, urls(text, wrapped)
    )

    # The wrapper gives way to the product's clean URL.
    assert preview["text"] == f"Deal: {FAN}"
    assert lines(summary)[0] == "Daraz ×1"
    assert fake_web.requested == [wrapped]


async def test_facebooks_link_wrapper_leading_to_facebook_is_removed(
    operator: int,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_web: FakeWeb,
) -> None:
    wrapped = "https://lm.facebook.com/l.php?u=y"
    fake_web.redirect(wrapped, "https://www.facebook.com/dealsbd")
    text = f"Deal: {FAN}\nFollow us: {wrapped}"

    preview, summary = await forward(
        send_update, run_jobs, fake_telegram, text, urls(text, FAN, wrapped)
    )

    assert preview["text"] == f"Deal: {FAN}"
    assert "Removed 1 social media link." in lines(summary)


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
    assert "Removed 1 social media link." in lines(summary)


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
    # The result line says what went out, not what was removed.
    assert results(fake_telegram)
    assert all("WhatsApp" not in line for line in results(fake_telegram))


async def test_a_social_link_behind_text_over_two_lines_takes_both(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = f"Deal: {FAN}\nJoin our\nWhatsApp group\nThanks"
    entities = [
        *urls(text, FAN),
        entity("text_link", text, "Join our\nWhatsApp group", url=WHATSAPP),
    ]

    preview, _ = await forward(send_update, run_jobs, fake_telegram, text, entities)

    expected = f"Deal: {FAN}\nThanks"
    assert preview["text"] == expected
    assert preview["entities"] == [entity("url", expected, FAN)]


async def test_a_link_that_stays_reaching_into_the_line_keeps_it(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = f"Grab the fan\nhere now, or {YOUTUBE}"
    entities = [
        entity("text_link", text, "fan\nhere now", url=FAN),
        *urls(text, YOUTUBE),
    ]

    preview, _ = await forward(send_update, run_jobs, fake_telegram, text, entities)

    # Only the YouTube link goes: the product link behind text reaches into its line.
    expected = "Grab the fan\nhere now, or"
    assert preview["text"] == expected
    assert preview["entities"] == [entity("text_link", expected, "fan\nhere now", url=FAN)]


async def test_a_post_with_nothing_left_once_its_social_links_are_removed_is_skipped(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = f"Join our WhatsApp group: {WHATSAPP}"

    await send_update(
        forwarded_post(OPERATOR_TELEGRAM_ID, text=text, entities=urls(text, WHATSAPP))
    )
    await run_jobs()

    assert fake_telegram.review_summaries() == []
    assert [p["text"] for p in fake_telegram.posts("sendMessage") if p["chat_id"] == MASTER] == [
        "Skipped a post you forwarded: nothing is left once its links are removed."
    ]


async def test_an_album_caption_loses_its_social_link_lines(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    caption = f"Fan deal {FAN}\nSubscribe: {YOUTUBE}"
    for update in forwarded_album(
        OPERATOR_TELEGRAM_ID,
        ["p1", "p2"],
        captions={0: caption},
        caption_entities={0: urls(caption, FAN, YOUTUBE)},
    ):
        await send_update(update)
    await asyncio.sleep(ALBUM_QUIET * 1.5)
    await run_jobs()

    [album] = [p for p in fake_telegram.posts("sendMediaGroup") if p["chat_id"] == MASTER]
    assert album["media"][0]["caption"] == f"Fan deal {FAN}"
    [summary] = fake_telegram.review_summaries()
    assert "Removed 1 social media link." in lines(summary)


async def test_a_post_with_media_keeps_it_when_its_only_text_was_a_social_link_line(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    caption = f"Subscribe: {YOUTUBE}"
    await send_update(
        forwarded_post(
            OPERATOR_TELEGRAM_ID,
            photo_file_ids=["p1"],
            caption=caption,
            caption_entities=urls(caption, YOUTUBE),
        )
    )
    await run_jobs()

    [photo] = [p for p in fake_telegram.posts("sendPhoto") if p["chat_id"] == MASTER]
    assert not photo.get("caption")
    assert len(fake_telegram.review_summaries()) == 1


async def test_a_telegram_invite_line_is_removed_whole(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    invite = "https://t.me/+wz9P_iGoxNAwYjc9"
    text = f"🔥 Fan 999৳ 👉 {FAN}\n📢 টেলিগ্রাম গ্রুপে জয়েন করুন: {invite}\n✅ স্টক সীমিত"

    preview, summary = await forward(
        send_update, run_jobs, fake_telegram, text, urls(text, FAN, invite)
    )

    assert preview["text"] == f"🔥 Fan 999৳ 👉 {FAN}\n✅ স্টক সীমিত"
    assert "Removed 1 social media link." in lines(summary)


async def test_a_mention_takes_its_line_only_when_nothing_else_is_linked(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = f"Fan 999৳ {FAN} @dealsbd\n📢 Follow us: @some_page_name\nLimited stock"
    entities = [
        *urls(text, FAN),
        entity("mention", text, "@dealsbd"),
        entity("mention", text, "@some_page_name"),
    ]

    preview, summary = await forward(send_update, run_jobs, fake_telegram, text, entities)

    expected = f"Fan 999৳ {FAN}\nLimited stock"
    assert preview["text"] == expected
    assert preview["entities"] == [entity("url", expected, FAN)]
    assert "Removed 2 @mentions." in lines(summary)


async def test_email_address_lines_are_removed_whatever_the_domain(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    text = (
        f"Fan 999৳ {FAN}\n"
        "📧 যোগাযোগ: deals.bd@gmail.com\n"
        "Support: support@shop.com.bd\n"
        "Or write to us\n"
        "Limited stock"
    )
    entities = [
        *urls(text, FAN),
        entity("email", text, "deals.bd@gmail.com"),
        entity("email", text, "support@shop.com.bd"),
        entity("text_link", text, "write to us", url="mailto:deals.bd@gmail.com"),
    ]

    preview, summary = await forward(send_update, run_jobs, fake_telegram, text, entities)

    assert preview["text"] == f"Fan 999৳ {FAN}\nLimited stock"
    assert "Removed 3 email addresses." in lines(summary)


@pytest.mark.parametrize(
    ("links", "expected"),
    [
        ([YOUTUBE, "@deals_admin"], "Removed 1 social media link and 1 @mention."),
        (["@deals_admin", "a@shop.example"], "Removed 1 @mention and 1 email address."),
        (
            [YOUTUBE, WHATSAPP, "@deals_admin", "a@shop.example", "b@shop.example"],
            "Removed 2 social media links, 1 @mention and 2 email addresses.",
        ),
    ],
)
async def test_the_summary_counts_each_kind_removed(
    operator: int,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    links: list[str],
    expected: str,
) -> None:
    text = "\n".join([f"Deal: {FAN}", *(f"More: {link}" for link in links)])
    kinds = {"@": "mention", "a": "email", "b": "email"}
    entities = [
        *urls(text, FAN),
        *(entity(kinds.get(link[0], "url"), text, link) for link in links),
    ]

    preview, summary = await forward(send_update, run_jobs, fake_telegram, text, entities)

    assert preview["text"] == f"Deal: {FAN}"
    assert expected in lines(summary)
