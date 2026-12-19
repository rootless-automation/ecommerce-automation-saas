"""A draft's post is read from the database only where it is needed: a draft row holds up
to three copies of the post (as forwarded, processed and publishable), and each step
that loaded the row whole made the database send them all
(docs/research/database-egress-after-the-health-check-fix.md)."""

import re

import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.exc import InvalidRequestError

from app import drafts
from app.models import Draft
from tests.conftest import LogIn, RunJobs, Webhook
from tests.fake_daraz import FakeDaraz
from tests.fake_telegram import FakeTelegram
from tests.review_helpers import forward_and_review, operator_with_channels, press
from tests.test_affiliate_conversion import WATCH, daraz_operator, link_post
from tests.test_secret_reads import statements
from tests.updates import forwarded_album

_CONTENT = re.compile(r"drafts\.(forwarded|processed|publishable)_content")
_PARTS = re.compile(r"drafts\.album_parts")


def _sent_back(statement: str) -> str:
    """The part of a statement that names what the database sends back."""
    if statement.lstrip().upper().startswith("SELECT"):
        return statement.split("FROM drafts")[0]
    return statement.partition("RETURNING")[2]


def reads(sent: list[str], what: re.Pattern[str] = _CONTENT) -> int:
    """How many statements made the database send a post (or an album's parts)."""
    return sum(1 for statement in sent if what.search(_sent_back(statement)))


async def test_a_post_is_read_a_few_times_from_forward_to_published(
    app: FastAPI,
    send_update: Webhook,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    # Two destination channels: a delivery to each.
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)

    with statements(app) as previewing:
        summary = await forward_and_review(
            send_update, run_jobs, fake_telegram, link_post(operator, WATCH)
        )
    with statements(app) as publishing:
        await press(send_update, summary, "Publish now", presser=operator)
        await run_jobs()

    assert len(fake_telegram.calls("sendMessage")) >= 2
    # As forwarded, to process its links; as processed, when they are recorded (nothing
    # yet); and to show it for review. It was 7 statements, each with every copy.
    assert reads(previewing) == 3
    # Once for the job, however many deliveries: it was once per queued delivery at every
    # claim, and with each look at where the draft stands.
    assert reads(publishing) == 1


async def test_an_albums_earlier_parts_are_not_read_as_each_part_arrives(
    app: FastAPI,
    send_update: Webhook,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
) -> None:
    operator = (await operator_with_channels(log_in, fake_telegram)).telegram_user_id
    parts = forwarded_album(operator, ["p1", "p2", "p3"], captions={0: "Three deals"})

    with statements(app) as collecting:
        for part in parts:
            await send_update(part)
    await run_jobs()

    assert reads(collecting, _PARTS) == 0
    [album] = fake_telegram.calls("sendMediaGroup")[:1]
    assert [item["media"] for item in album["media"]] == ["p1", "p2", "p3"]


async def test_a_draft_loaded_without_its_post_does_not_read_it_behind_the_callers_back(
    app: FastAPI,
    send_update: Webhook,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)
    await forward_and_review(send_update, run_jobs, fake_telegram, link_post(operator, WATCH))

    async with app.state.sessionmaker() as db:
        with statements(app) as sent:
            draft = await db.scalar(select(Draft).options(*drafts.without_content()))
            assert draft is not None
            await drafts.lock_again(db, draft)
        assert reads(sent) == 0
        with pytest.raises(InvalidRequestError):
            _ = draft.publishable_content
        post = await drafts.content_to_publish(db, draft.id)
        assert post is not None and (post.text or "").startswith("Deal: https://s.daraz.com.bd/")
