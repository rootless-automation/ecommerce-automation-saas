"""Protected channels (ADR-0013): keeping a listened channel's *protected* mark as Telegram
says it, telling the operator once when a channel they listen to becomes protected, and
the note in the master channel for a post that could not be copied.

A protected channel's posts can't be forwarded; they reach the bot as copies
(app.listener.pickups), and only while the operator has switched *Copy protected posts* on
for that channel and the system owner allows copying at all.
"""

import logging
import uuid

import procrastinate
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import identity, master_channel
from app.jobs import Jobs, tasks
from app.listener.mtproto import CopyProblem
from app.log import log_context
from app.models import ListenedChannel, ListenerPickup
from app.telegram import tasks as telegram_tasks
from app.telegram.client import TelegramClient
from app.telegram.rate_limit import SendRateLimiter, take_turn

logger = logging.getLogger(__name__)

# The largest file the listener copies: a post with a larger one is skipped. Fixed, not a
# setting (ADR-0013).
COPY_MAX_FILE_BYTES = 50 * 1024 * 1024


def copied(channel: ListenedChannel, *, copy_available: bool) -> bool:
    """Whether a protected channel's posts go to the bot as copies: the operator's choice
    for the channel, while the system owner allows copying."""
    return channel.copy_protected and copy_available


def record(channel: ListenedChannel, protected: bool, *, copy_available: bool) -> bool:
    """The channel's mark follows what Telegram says now (the caller commits). A channel
    being listened to that becomes protected, and is not to be copied, is no longer picked
    up: its operator is to be told, once each time it becomes protected. Returns whether
    to tell them: with `alert`, once the change is committed (the alert's job reads the
    channel, and would say nothing of a mark it can't see yet)."""
    if channel.protected == protected:
        return False
    channel.protected = protected
    with log_context(operator_id=channel.user_id, chat_id=channel.chat_id):
        if not protected:
            logger.info("listened channel is no longer protected: forwarded from again")
        elif channel.listening and not copied(channel, copy_available=copy_available):
            logger.info("listened channel became protected: no longer picked up")
            return True
        else:
            logger.info("listened channel became protected")
    return False


async def alert(jobs: Jobs, user_id: uuid.UUID, channel_id: uuid.UUID) -> None:
    """Tell the operator that a channel they listen to became protected and is no longer
    picked up. Only after the mark is committed (see `record`)."""
    await jobs.defer_protected_channel_alert(user_id, channel_id)


def alert_text(title: str, *, copy_available: bool) -> str:
    text = (
        f"⚠ {title} has switched on “Restrict saving content”, so its posts can no longer "
        "be forwarded and are not picked up."
    )
    if copy_available:
        text += (
            " To pick them up again, switch on “Copy protected posts” for it in the portal, "
            "under Listener."
        )
    return text


@tasks.task(name="protected_channel_alert", pass_context=True)
async def protected_channel_alert_job(
    context: procrastinate.JobContext, user_id: str, channel_id: str
) -> None:
    """Tell the operator, in the operator chat, that a channel they listen to became
    protected and is not picked up. Nothing if that is no longer so."""
    dependencies = context.additional_context
    sessionmaker: async_sessionmaker[AsyncSession] = dependencies["sessionmaker"]
    telegram: TelegramClient = dependencies["telegram"]
    copy_available: bool = dependencies["settings"].listener_copy_protected
    async with sessionmaker() as db:
        chat_id = await identity.telegram_user_id_of(db, uuid.UUID(user_id))
        channel = await db.get(ListenedChannel, uuid.UUID(channel_id))
    if (
        chat_id is None
        or channel is None
        or not (channel.protected and channel.listening)
        or copied(channel, copy_available=copy_available)
    ):
        return
    with (
        log_context(operator_id=user_id),
        telegram_tasks.permanent_errors_ignored("protected channel alert not sent"),
    ):
        await telegram.send_message(
            chat_id, alert_text(channel.title, copy_available=copy_available)
        )


def _megabytes(size: int) -> int:
    return size // (1024 * 1024)


def skipped_text(title: str, problem: CopyProblem, detail: str, *, attempts: int) -> str:
    reasons = {
        CopyProblem.TOO_LARGE: (
            f"it has a file over {_megabytes(COPY_MAX_FILE_BYTES)} MB, which is not copied "
            "from a protected channel"
        ),
        CopyProblem.TOO_LONG: "its text is longer than your listener account can send",
        CopyProblem.NO_ANSWER: f"copying it got no answer from Telegram {attempts} times",
        CopyProblem.REFUSED: f"Telegram refused the copy ({detail or 'no reason given'})",
    }
    return f"Skipped a post from {title}: {reasons[problem]}."


@tasks.task(name="copy_skipped_note", pass_context=True)
async def copy_skipped_note_job(
    context: procrastinate.JobContext, pickup_id: str, problem: str, detail: str, attempts: int
) -> None:
    """Say in the operator's master channel, in its turn, that a post of a protected
    channel was skipped, from where and why. Without a usable master channel the note is
    dropped: a skipped post is not held."""
    dependencies = context.additional_context
    sessionmaker: async_sessionmaker[AsyncSession] = dependencies["sessionmaker"]
    telegram: TelegramClient = dependencies["telegram"]
    limiter: SendRateLimiter = dependencies["master_rate_limiter"]
    async with sessionmaker() as db:
        pickup = await db.get(ListenerPickup, uuid.UUID(pickup_id))
        if pickup is None:
            return
        channel = await db.get(ListenedChannel, pickup.listened_channel_id)
        chat_id = await master_channel.usable_chat_id(db, pickup.user_id)
    with log_context(operator_id=pickup.user_id, chat_id=pickup.chat_id, reason=problem):
        if channel is None or chat_id is None:
            logger.info("no usable master channel: skip note dropped")
            return
        text = skipped_text(channel.title, CopyProblem(problem), detail, attempts=attempts)
        if channel.username:
            text += f"\nhttps://t.me/{channel.username}/{pickup.message_id}"
        # MustWait (the channel is busy) has the job come back for the turn booked here.
        await take_turn(limiter, chat_id, key=f"{pickup_id}:copy-skipped")
        with telegram_tasks.permanent_errors_ignored("skip note not sent"):
            await telegram.send_message(chat_id, text, link_preview=False)
