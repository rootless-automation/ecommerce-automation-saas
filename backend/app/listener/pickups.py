"""Pickups: posts the listener heard in a listened channel and sent to the bot: forwarded,
or, from a protected channel whose operator agreed to it, sent as a copy (ADR-0013).

The listener side (`handle_post`) decides whether a post goes to the bot and records a
pickup, which puts it in the account's line of forwards (`ForwardLine`). The webhook
side (`listener_owner`, `match_forward`) recognises the
forward when the bot receives it: it routes a listener account's forwards to its operator,
and tells a listened forward (and its channel) from one the operator made by hand, even
when the listener is the operator's own account.

Then the listener's copy goes from its chat with the bot. That needs both sides done: the
bot has stored the forward, and the listener has recorded the copy's message IDs (which
`forward` returns). Either can finish first, so the one finishing second queues the delete;
the pickup's row lock orders them.

A copy has no forward origin: it replies to a marker message (app.listener.marker) with
the pickup's token, which is how the webhook finds its pickup (`match_copy`).
"""

import asyncio
import logging
import secrets
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import procrastinate
from sqlalchemy import ColumnElement, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import connections, identity, publishing_settings
from app.identity import resolve_operator, telegram_user_id_of
from app.jobs import Jobs, tasks
from app.links.merchants import MerchantAdapter
from app.listener import connection, marker, protected
from app.listener.mtproto import (
    CannotCopy,
    ChannelPost,
    ChatKind,
    Client,
    CopyProblem,
    LoginRefused,
    Refusal,
    TelegramUnreachable,
)
from app.log import log_context
from app.models import (
    Channel,
    ListenedChannel,
    ListenerConnection,
    ListenerPickup,
    MasterChannel,
)
from app.telegram import tasks as telegram_tasks
from app.telegram.client import TelegramClient
from app.telegram.updates import SourceChannel

if TYPE_CHECKING:
    from app.listener.runtime import Listener

logger = logging.getLogger(__name__)

# Telegram asks to wait (FloodWait) at most this many times for one forward, and a copy
# gets no answer in time at most this many times.
_FORWARD_ATTEMPTS = 3


@dataclass(frozen=True)
class ForwardingSettings:
    """What the listener needs to know to handle posts."""

    # The bot: where forwards go (its @username, or its user ID), and its user ID.
    forward_to: str | int
    bot_id: int
    adapters: Sequence[MerchantAdapter]
    flood_wait_max_seconds: float
    # Whether protected channels' posts may be copied at all (the system owner's
    # setting), and the largest file that is.
    copy_protected: bool = True
    copy_max_file_bytes: int = protected.COPY_MAX_FILE_BYTES


def _merchants_of(post: ChannelPost, adapters: Sequence[MerchantAdapter]) -> set[str]:
    """The enabled merchants the post has links of."""
    return {adapter.id for adapter in adapters for url in post.urls if adapter.matches(url)}


def worth_forwarding(post: ChannelPost, forwarding: ForwardingSettings) -> bool:
    """A post with a link of an enabled merchant (a Freebie link is one: the bot decides
    what becomes of its post), and not the bot's own."""
    if forwarding.bot_id in (post.sender_id, post.via_bot_id):
        return False
    return bool(_merchants_of(post, forwarding.adapters))


async def may_use_bot(db: AsyncSession, user_id: uuid.UUID) -> int | None:
    """The operator's own Telegram user ID (their chat with the bot), while they may still
    use the bot; None once they are off the allowlist."""
    telegram_user_id = await telegram_user_id_of(db, user_id)
    if telegram_user_id is None or await resolve_operator(db, telegram_user_id) != user_id:
        return None
    return telegram_user_id


async def handle_post(
    sessionmaker: async_sessionmaker[AsyncSession],
    jobs: Jobs,
    client: Client,
    user_id: uuid.UUID,
    post: ChannelPost,
    forwarding: ForwardingSettings,
    line: "ForwardLine",
) -> None:
    """A post heard in one of the operator's chats: put it in the account's line of
    forwards to the bot if it is in a listened channel, not the bot's own, and has a link
    of an enabled merchant, and work the line. A protected channel's post is put in line
    only while its posts are copied (ADR-0013). Then the channel's last seen message is
    this one (catch-up starts after it), unless Telegram ended the session first
    (LoginRefused): catch-up after reconnecting finds it. A post still in line then is
    not lost: its pickup keeps it there."""
    with log_context(operator_id=user_id, chat_id=post.chat_id, message_id=post.message_ids[0]):
        async with sessionmaker() as db:
            channel = await db.scalar(
                select(ListenedChannel).where(
                    ListenedChannel.user_id == user_id,
                    ListenedChannel.chat_id == post.chat_id,
                    ListenedChannel.listening,
                )
            )
            if channel is None:
                return
            channel_id = channel.id
            became_protected = post.protected is not None and protected.record(
                channel, post.protected, copy_available=forwarding.copy_protected
            )
            # Any post heard counts: it shows the listener is hearing the channel.
            await db.execute(
                update(ListenerConnection)
                .where(ListenerConnection.user_id == user_id)
                .values(last_post_at=datetime.now(UTC))
            )
            if channel.protected and not protected.copied(
                channel, copy_available=forwarding.copy_protected
            ):
                logger.debug("post of a protected channel that is not copied, skipped")
                in_line = False
            else:
                in_line = await _pick_up(
                    db, user_id, channel_id, ChatKind(channel.kind), post, forwarding
                )
            await db.commit()
        if became_protected:
            await protected.alert(jobs, user_id, channel_id)
        if in_line:
            await line.work(sessionmaker, jobs, client, user_id, forwarding)
        await mark_seen(sessionmaker, user_id, post.chat_id, max(post.message_ids))


async def mark_seen(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    chat_id: int,
    message_id: int,
) -> None:
    """The listener has handled the channel's posts up to `message_id` (never backwards:
    live and catch-up posts may be handled out of order)."""
    async with sessionmaker() as db:
        await db.execute(
            update(ListenedChannel)
            .where(ListenedChannel.user_id == user_id, ListenedChannel.chat_id == chat_id)
            .values(
                last_seen_message_id=func.greatest(
                    func.coalesce(ListenedChannel.last_seen_message_id, 0), message_id
                )
            )
        )
        await db.commit()


def _waiting(user_id: uuid.UUID) -> ColumnElement[bool]:
    """The operator's pickups still in line: not forwarded, and none of their messages
    seen by the bot (one skipped or given up counts as all seen)."""
    return (
        (ListenerPickup.user_id == user_id)
        & (func.jsonb_array_length(ListenerPickup.forwarded_message_ids) == 0)
        & (ListenerPickup.matched == 0)
    )


class ForwardLine:
    """Each listener account's forwards to the bot, made one at a time, oldest pickup
    first, with a gap between them: a campaign has hundreds of posts arrive together, and
    an account that forwards them all at once is told to wait (FloodWait) or worse.

    The line is the operator's pickups not yet forwarded, so it survives a restart.
    Whoever puts a post in line works the line (`work`), as does the listener's regular
    check: the first works it, the others wait and find their post done. When Telegram
    asks the account to wait, the whole line waits: a short wait is waited out, a long
    one frees whoever is working it, and the line is worked again once it has passed.

    A post that has waited longer than the operator's catch-up window is given up, like
    a post missed for that long, and the operator is told how many."""

    def __init__(self, *, gap_seconds: float) -> None:
        self._gap_seconds = gap_seconds
        self._locks: dict[uuid.UUID, asyncio.Lock] = {}
        # When (monotonic) each account last forwarded, and until when it must wait.
        self._last_forward: dict[uuid.UUID, float] = {}
        self._paused_until: dict[uuid.UUID, float] = {}

    async def work(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        jobs: Jobs,
        client: Client,
        user_id: uuid.UUID,
        forwarding: ForwardingSettings,
    ) -> None:
        """Forward what is in the operator's line, until it is empty or Telegram asks
        for a long wait. Raises LoginRefused (SESSION_ENDED) when the session no longer
        works and TelegramUnreachable when Telegram can't be reached: the post stays in
        line for the next time. An unexpected error is raised too, after its post left
        the line, so that it can't hold up the others for good."""
        async with self._locks.setdefault(user_id, asyncio.Lock()):
            given_up = 0
            window_minutes = 0
            try:
                while time.monotonic() >= self._paused_until.get(user_id, 0.0):
                    async with sessionmaker() as db:
                        pickup = await db.scalar(
                            select(ListenerPickup)
                            .where(_waiting(user_id))
                            # Oldest first; posts of one channel heard in the same
                            # second, in the channel's order.
                            .order_by(
                                func.date_trunc("second", ListenerPickup.picked_up_at),
                                ListenerPickup.chat_id,
                                ListenerPickup.message_id,
                            )
                            .limit(1)
                        )
                        if pickup is None:
                            return
                        window_minutes = (
                            await publishing_settings.view(db, user_id)
                        ).catch_up_minutes
                        too_old = datetime.now(UTC) - timedelta(minutes=window_minutes)
                        if pickup.picked_up_at < too_old:
                            # Counted as all seen: it leaves the line for good.
                            pickup.matched = len(pickup.message_ids)
                            await db.commit()
                            given_up += 1
                            with log_context(chat_id=pickup.chat_id, message_id=pickup.message_id):
                                logger.error("listened post given up: it waited too long")
                            continue
                    since_last = time.monotonic() - self._last_forward.get(user_id, -1e9)
                    if since_last < self._gap_seconds:
                        await asyncio.sleep(self._gap_seconds - since_last)
                    with log_context(chat_id=pickup.chat_id, message_id=pickup.message_id):
                        await self._send(sessionmaker, jobs, client, pickup, forwarding)
            finally:
                if given_up:
                    await jobs.defer_forwards_given_up_note(
                        user_id, skipped=given_up, window_minutes=window_minutes
                    )

    async def waiting(
        self, sessionmaker: async_sessionmaker[AsyncSession], user_id: uuid.UUID
    ) -> tuple[int, float]:
        """How many of the operator's posts are in line, and for how many seconds the
        oldest has been."""
        async with sessionmaker() as db:
            count, oldest = (
                await db.execute(
                    select(func.count(), func.min(ListenerPickup.picked_up_at)).where(
                        _waiting(user_id)
                    )
                )
            ).one()
        if not count:
            return 0, 0.0
        return count, (datetime.now(UTC) - oldest).total_seconds()

    async def _send(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        jobs: Jobs,
        client: Client,
        pickup: ListenerPickup,
        forwarding: ForwardingSettings,
    ) -> None:
        """Send one post of the line to the bot: forwarded, or as a copy when its channel
        is protected. It stays in line when Telegram asks the account to wait long, and
        leaves it when it can't be sent at all: a forward that can't be made is dropped,
        a copy that can't be made is skipped with a note in the master channel."""
        user_id = pickup.user_id
        wait_seconds = 0.0
        flood_waits = no_answers = 0
        while True:
            async with sessionmaker() as db:
                channel = await db.get(ListenedChannel, pickup.listened_channel_id)
                if channel is None:
                    # The operator removed the channel; its pickups went with it.
                    return
                copying = channel.protected
                if copying and not protected.copied(
                    channel, copy_available=forwarding.copy_protected
                ):
                    logger.info("listened post not sent: its channel is protected, not copied")
                    await db.execute(delete(ListenerPickup).where(ListenerPickup.id == pickup.id))
                    await db.commit()
                    return
                # Recorded per attempt, so the forward is matched however long it waited.
                values: dict[str, Any] = {"attempted_at": datetime.now(UTC)}
                token = pickup.copy_token or secrets.token_urlsafe(16)
                if copying:
                    values["copy_token"] = pickup.copy_token = token
                await db.execute(
                    update(ListenerPickup).where(ListenerPickup.id == pickup.id).values(**values)
                )
                await db.commit()
            try:
                if copying:
                    sent = await client.copy(
                        pickup.chat_id,
                        pickup.message_ids,
                        forwarding.forward_to,
                        token=token,
                        max_file_bytes=forwarding.copy_max_file_bytes,
                    )
                else:
                    sent = await client.forward(
                        pickup.chat_id, pickup.message_ids, forwarding.forward_to
                    )
            except CannotCopy as cannot:
                self._last_forward[user_id] = time.monotonic()
                no_answers += cannot.problem is CopyProblem.NO_ANSWER
                if cannot.problem is CopyProblem.NO_ANSWER and no_answers < _FORWARD_ATTEMPTS:
                    logger.warning("copy of a listened post got no answer; trying again")
                    continue
                await _skip_copy(sessionmaker, jobs, pickup.id, cannot, attempts=no_answers)
                return
            except LoginRefused as refused:
                if refused.refusal is Refusal.SESSION_ENDED:
                    # Still in line: sent after the operator reconnects.
                    raise
                if refused.refusal is Refusal.FORWARDS_RESTRICTED and not copying:
                    # The channel is protected and the mark didn't say so yet.
                    if await _found_protected(sessionmaker, jobs, pickup, forwarding):
                        continue
                    await _drop(sessionmaker, pickup.id)
                    return
                if refused.refusal is not Refusal.FLOOD_WAIT:
                    if copying:
                        await _skip_copy(
                            sessionmaker,
                            jobs,
                            pickup.id,
                            CannotCopy(CopyProblem.REFUSED, refused.reason),
                            attempts=no_answers,
                        )
                    else:
                        logger.warning("listened post not forwarded: %s", refused.reason)
                        await _drop(sessionmaker, pickup.id)
                    return
                wait_seconds = refused.wait_seconds
                flood_waits += 1
                if wait_seconds > forwarding.flood_wait_max_seconds:
                    break
                # The lock is held: nothing else of the account goes meanwhile.
                await asyncio.sleep(wait_seconds)
                if flood_waits >= _FORWARD_ATTEMPTS:
                    break
            except TelegramUnreachable:
                # Still in line: sent once Telegram answers again.
                raise
            except Exception:
                # A bug, most likely: out of the line, or it would be tried for ever and
                # hold up the rest. Catch-up or hearing it again may pick it up.
                await _drop(sessionmaker, pickup.id)
                raise
            else:
                self._last_forward[user_id] = time.monotonic()
                if not sent:
                    # Telegram took the request and sent nothing (the post is gone).
                    logger.warning("listened post not forwarded: nothing came of it")
                    await _drop(sessionmaker, pickup.id)
                    return
                async with sessionmaker() as db:
                    matched = await db.scalar(
                        update(ListenerPickup)
                        .where(ListenerPickup.id == pickup.id)
                        .values(forwarded_message_ids=sent)
                        .returning(ListenerPickup.matched)
                    )
                    await db.commit()
                if copying:
                    logger.info("listened post sent to the bot as a copy")
                else:
                    logger.info("listened post forwarded to the bot")
                if matched:
                    # The bot had it already (the webhook can beat the call returning).
                    await jobs.defer_delete_listener_forward(pickup.id)
                return
        # At least a moment, so a wait of no seconds isn't asked for again at once.
        self._paused_until[user_id] = time.monotonic() + max(wait_seconds, 1.0)
        logger.warning(
            "Telegram asks the listener account to wait %d s: its forwards wait", wait_seconds
        )


async def _drop(sessionmaker: async_sessionmaker[AsyncSession], pickup_id: uuid.UUID) -> None:
    """Not at the bot: the post may be picked up again if heard again."""
    async with sessionmaker() as db:
        await db.execute(delete(ListenerPickup).where(ListenerPickup.id == pickup_id))
        await db.commit()


async def _found_protected(
    sessionmaker: async_sessionmaker[AsyncSession],
    jobs: Jobs,
    pickup: ListenerPickup,
    forwarding: ForwardingSettings,
) -> bool:
    """Telegram refused a forward because the channel is protected: mark it so (its
    operator is told if it is then no longer picked up). Whether its posts are copied."""
    async with sessionmaker() as db:
        channel = await db.get(ListenedChannel, pickup.listened_channel_id, with_for_update=True)
        if channel is None:
            return False
        tell = protected.record(channel, True, copy_available=forwarding.copy_protected)
        copied = protected.copied(channel, copy_available=forwarding.copy_protected)
        await db.commit()
    if tell:
        await protected.alert(jobs, pickup.user_id, pickup.listened_channel_id)
    return copied


async def _skip_copy(
    sessionmaker: async_sessionmaker[AsyncSession],
    jobs: Jobs,
    pickup_id: uuid.UUID,
    cannot: CannotCopy,
    *,
    attempts: int,
) -> None:
    """A post that can't be copied leaves the line for good, counted as all seen (it is
    not picked up again), with a note in the operator's master channel saying why."""
    async with sessionmaker() as db:
        await db.execute(
            update(ListenerPickup)
            .where(ListenerPickup.id == pickup_id)
            .values(matched=func.jsonb_array_length(ListenerPickup.message_ids))
        )
        await db.commit()
    logger.warning("listened post not copied: %s (%s)", cannot.problem.value, cannot.detail)
    await jobs.defer_copy_skipped_note(
        pickup_id, problem=cannot.problem.value, detail=cannot.detail, attempts=attempts
    )


async def _pick_up(
    db: AsyncSession,
    user_id: uuid.UUID,
    channel_id: uuid.UUID,
    kind: ChatKind,
    post: ChannelPost,
    forwarding: ForwardingSettings,
) -> bool:
    """Record the pickup of a post that should go to the bot, which puts it in the line of
    forwards. False if it shouldn't go, or has gone already (heard twice); True again for
    one heard twice that is still in line."""
    # Never the operator's own destination channels: auto-publish would loop.
    is_destination = await db.scalar(
        select(Channel.id).where(Channel.user_id == user_id, Channel.chat_id == post.chat_id)
    )
    if is_destination is not None:
        logger.warning("listened channel is a destination channel; post skipped")
        return False
    # Nor their master channel: its posts are the bot's own drafts.
    is_master = await db.scalar(
        select(MasterChannel.id).where(
            MasterChannel.user_id == user_id, MasterChannel.chat_id == post.chat_id
        )
    )
    if is_master is not None:
        logger.warning("listened channel is the master channel; post skipped")
        return False
    if not worth_forwarding(post, forwarding):
        logger.debug("post without a merchant link, or the bot's own, skipped")
        return False
    if await may_use_bot(db, user_id) is None:
        logger.info("operator may no longer use the bot; post skipped")
        return False
    pickup_id: uuid.UUID | None = await db.scalar(
        insert(ListenerPickup)
        .values(
            id=uuid.uuid4(),
            user_id=user_id,
            listened_channel_id=channel_id,
            chat_id=post.chat_id,
            message_id=post.message_ids[0],
            message_ids=list(post.message_ids),
            **_origin(post, kind),
        )
        .on_conflict_do_nothing(
            index_elements=[
                ListenerPickup.user_id,
                ListenerPickup.chat_id,
                ListenerPickup.message_id,
            ]
        )
        .returning(ListenerPickup.id)
    )
    if pickup_id is None:
        still_waiting = await db.scalar(
            select(ListenerPickup.id).where(
                _waiting(user_id),
                ListenerPickup.chat_id == post.chat_id,
                ListenerPickup.message_id == post.message_ids[0],
            )
        )
        logger.info("post already picked up")
        return still_waiting is not None
    # Its pickup stays, so a post heard again (live and in catch-up) is counted once.
    merchants = _merchants_of(post, forwarding.adapters)
    if await connections.skip_if_expired(db, user_id, merchants):
        # Nothing of it will be forwarded: counted as all matched, so the operator
        # forwarding the post by hand (from their own account, also the listener) is
        # not taken for the listener.
        await db.execute(
            update(ListenerPickup)
            .where(ListenerPickup.id == pickup_id)
            .values(matched=len(post.message_ids))
        )
        logger.info("post skipped: its merchants' connections are expired")
        return False
    return True


def _origin(post: ChannelPost, kind: ChatKind) -> dict[str, Any]:
    """The origin the bot will see on the listener's forward of the post: where a repost
    came from, else the channel post itself; only a date for a group's own post."""
    repost = post.forwarded_from
    if repost is not None:
        channel = repost.chat_id is not None
        return {
            "origin_chat_id": repost.chat_id,
            "origin_message_ids": list(repost.message_ids) if channel else None,
            "origin_date": repost.date,
        }
    if kind is ChatKind.CHANNEL:
        return {
            "origin_chat_id": post.chat_id,
            "origin_message_ids": list(post.message_ids),
            "origin_date": post.date,
        }
    return {"origin_chat_id": None, "origin_message_ids": None, "origin_date": post.date}


async def listener_owner(db: AsyncSession, sender_id: int) -> tuple[uuid.UUID, int] | None:
    """The operator whose active listener account this Telegram user is, and their own
    Telegram user ID (their operator chat with the bot); None if it isn't one, or its
    operator may no longer use the bot."""
    user_id = await connection.owner_of_account(db, sender_id)
    if user_id is None:
        return None
    operator_telegram_id = await may_use_bot(db, user_id)
    if operator_telegram_id is None:
        return None
    return user_id, operator_telegram_id


@dataclass(frozen=True)
class MatchedForward:
    pickup_id: uuid.UUID
    listened_channel_id: uuid.UUID
    # Whether to delete the listener's copy now: the first of the forward's messages to
    # reach the bot, after the listener recorded the copy's IDs.
    delete_copy: bool
    # For a post sent as a copy (ADR-0013), what the copy can't carry: the post's URL
    # buttons, and the source channel a forward would name.
    buttons: marker.Buttons | None = None
    source_channel: SourceChannel | None = None


async def match_forward(
    db: AsyncSession,
    user_id: uuid.UUID,
    sender_id: int,
    message: dict[str, Any],
    *,
    within: timedelta,
) -> MatchedForward | None:
    """The listener's pickup a forward the bot received is for, if the operator's listener
    account sent it and it matches a recent pickup with messages not yet matched, on the
    origin recorded at pickup: by chat and message ID for a channel origin (the listened
    channel's own post, or the channel a repost came from), else by date (a forward from
    a group, or of a person, doesn't say which chat). Not committed: it commits with the
    draft."""
    if await connection.active_account(db, user_id) != sender_id:
        return None
    origin = message.get("forward_origin") or {}
    found: ColumnElement[bool]
    if origin.get("type") == "channel":
        chat_id = int((origin.get("chat") or {}).get("id", 0))
        found = (ListenerPickup.origin_chat_id == chat_id) & (
            ListenerPickup.origin_message_ids.contains([int(origin.get("message_id", 0))])
        )
    elif "date" in origin:
        found = (ListenerPickup.origin_date == int(origin["date"])) & (
            ListenerPickup.origin_chat_id.is_(None)
        )
    else:
        return None
    pickup = await db.scalar(
        select(ListenerPickup)
        .where(
            ListenerPickup.user_id == user_id,
            ListenerPickup.attempted_at > datetime.now(UTC) - within,
            ListenerPickup.matched < func.jsonb_array_length(ListenerPickup.message_ids),
            found,
        )
        .order_by(ListenerPickup.picked_up_at)
        .limit(1)
        .with_for_update()
    )
    if pickup is None:
        if sender_id == await telegram_user_id_of(db, user_id):
            # The operator's own account listens: a forward by hand is expected.
            logger.info("forward from the operator's own account matched no pickup")
        else:
            logger.warning("listener forward matched no pickup: taken as forwarded by hand")
        return None
    first = pickup.matched == 0
    pickup.matched += 1
    return MatchedForward(
        pickup.id, pickup.listened_channel_id, first and bool(pickup.forwarded_message_ids)
    )


async def match_copy(
    db: AsyncSession,
    user_id: uuid.UUID,
    sender_id: int,
    message: dict[str, Any],
    *,
    within: timedelta,
) -> MatchedForward | None:
    """The listener's pickup that a message which is not a forward is the copy of
    (ADR-0013): the operator's listener account sent it as a reply to a marker with a
    recent pickup's token. None for anything else an account writes to the bot. Not
    committed: it commits with the draft. A redelivered message matches again; the draft
    is what tells it from the first."""
    mark = marker.of_reply(message)
    if mark is None or await connection.active_account(db, user_id) != sender_id:
        return None
    pickup = await db.scalar(
        select(ListenerPickup)
        .where(
            ListenerPickup.user_id == user_id,
            ListenerPickup.copy_token == mark.token,
            ListenerPickup.attempted_at > datetime.now(UTC) - within,
        )
        .with_for_update()
    )
    if pickup is None:
        logger.warning("reply to a marker matched no pickup: ignored")
        return None
    username = await db.scalar(
        select(ListenedChannel.username).where(ListenedChannel.id == pickup.listened_channel_id)
    )
    first = pickup.matched == 0
    pickup.matched += 1
    return MatchedForward(
        pickup.id,
        pickup.listened_channel_id,
        first and bool(pickup.forwarded_message_ids),
        buttons=mark.buttons,
        source_channel=SourceChannel(
            chat_id=pickup.chat_id, username=username, message_id=pickup.message_id
        ),
    )


async def prune(sessionmaker: async_sessionmaker[AsyncSession], *, keep: timedelta) -> None:
    async with sessionmaker() as db:
        await db.execute(
            delete(ListenerPickup).where(ListenerPickup.picked_up_at < datetime.now(UTC) - keep)
        )
        await db.commit()


@tasks.task(name="delete_listener_forward", pass_context=True)
async def delete_listener_forward_job(context: procrastinate.JobContext, pickup_id: str) -> None:
    """Delete the listener's forward from its own side of its chat with the bot. Best
    effort: a failure is logged, not retried."""
    dependencies = context.additional_context
    sessionmaker: async_sessionmaker[AsyncSession] = dependencies["sessionmaker"]
    listener: Listener = dependencies["listener"]
    async with sessionmaker() as db:
        pickup = await db.get(ListenerPickup, uuid.UUID(pickup_id))
    if pickup is None or not pickup.forwarded_message_ids:
        logger.info("listener forward not deleted: not known")
        return
    with log_context(operator_id=pickup.user_id):
        try:
            await listener.delete_forward(pickup.user_id, pickup.forwarded_message_ids)
        except Exception:
            logger.warning("listener forward not deleted", exc_info=True)
            return
        logger.info("listener forward deleted")


def given_up_note_text(*, skipped: int, window_minutes: int) -> str:
    posts = "post" if skipped == 1 else "posts"
    return (
        f"Telegram slowed your listener account down; skipped {skipped} {posts} that waited "
        f"more than {window_minutes} min."
    )


@tasks.task(name="forwards_given_up_note", pass_context=True)
async def forwards_given_up_note_job(
    context: procrastinate.JobContext, user_id: str, skipped: int, window_minutes: int
) -> None:
    """Tell the operator, in the operator chat, how many listened posts were given up
    after waiting too long to be forwarded."""
    dependencies = context.additional_context
    sessionmaker: async_sessionmaker[AsyncSession] = dependencies["sessionmaker"]
    telegram: TelegramClient = dependencies["telegram"]
    async with sessionmaker() as db:
        chat_id = await identity.telegram_user_id_of(db, uuid.UUID(user_id))
    if chat_id is None:
        return
    with (
        log_context(operator_id=user_id),
        telegram_tasks.permanent_errors_ignored("given-up note not sent"),
    ):
        await telegram.send_message(
            chat_id, given_up_note_text(skipped=skipped, window_minutes=window_minutes)
        )
