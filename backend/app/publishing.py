"""The publisher: sends an approved draft to each destination channel at most once, then
reports the result in the review summary and deletes the draft.

At most once: a delivery is committed as `sending` before its post is sent. It is sent
again only when the send certainly did not happen (Telegram refused it, or the
connection never opened). When that is unclear (no answer came back, a server error, or
the process died mid-send), it is reported as unknown rather than risking a second post.

Never stuck: the job is safe to run again after any error, so it retries them all.
If it still gives up, startup and /tick queue it again (`resume_interrupted`).
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

import procrastinate
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import channels, drafts, duplicates, master_channel
from app.channels import ChannelStatus
from app.config import Settings
from app.drafts import DraftStatus
from app.jobs import MAX_RETRIES, Jobs, tasks
from app.log import log_context
from app.models import Channel, Delivery, Draft
from app.telegram import tasks as telegram_tasks
from app.telegram.client import TelegramClient, TelegramError
from app.telegram.rate_limit import (
    MustWait,
    SendRateLimiter,
    pause_within_a_turn,
    take_turn,
)
from app.telegram.updates import ForwardedContent

logger = logging.getLogger(__name__)


class DeliveryStatus(StrEnum):
    QUEUED = "queued"
    SENDING = "sending"
    SENT = "sent"
    # The post may or may not have gone out; it is not sent again.
    UNKNOWN = "unknown"
    FAILED = "failed"


CHANNEL_PROBLEM = {
    ChannelStatus.BOT_NOT_ADMIN: "bot not admin",
    ChannelStatus.UNREACHABLE: "unreachable",
}
CHANNEL_REMOVED = "channel removed"
MAYBE_POSTED = "may have been posted; check the channel"


async def has_channels(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Whether the operator has a destination channel to publish to."""
    return (
        await db.scalar(select(Channel.id).where(Channel.user_id == user_id).limit(1))
    ) is not None


async def start(db: AsyncSession, draft: Draft) -> bool:
    """Queue one delivery per destination channel of the draft's operator and mark the
    draft publishing; the caller commits. False (and nothing changes) when the operator
    has no channels."""
    rows = (
        await db.execute(
            select(Channel.id, Channel.title, Channel.username)
            .where(Channel.user_id == draft.user_id)
            .order_by(Channel.created_at, Channel.id)
        )
    ).all()
    if not rows:
        return False
    db.add_all(
        Delivery(
            draft_id=draft.id,
            channel_id=row.id,
            channel_name=_name(row.title, row.username),
            position=position,
            status=DeliveryStatus.QUEUED,
        )
        for position, row in enumerate(rows)
    )
    draft.status = DraftStatus.PUBLISHING
    return True


async def resume_interrupted(sessionmaker: async_sessionmaker[AsyncSession], jobs: Jobs) -> None:
    """Queue publishing again for drafts left half-published: by a previous process, or
    by a job that gave up. Harmless when the job is still queued or running."""
    async with sessionmaker() as db:
        draft_ids = list(
            await db.scalars(select(Draft.id).where(Draft.status == DraftStatus.PUBLISHING))
        )
    for draft_id in draft_ids:
        await jobs.defer_publish(draft_id)
    if draft_ids:
        with log_context(drafts=len(draft_ids)):
            logger.info("resumed interrupted publishing")


@tasks.task(name="publish", pass_context=True)
async def publish_job(
    context: procrastinate.JobContext, draft_id: str, announce: bool = False
) -> None:
    settings: Settings = context.additional_context["settings"]
    jobs: Jobs = context.additional_context["jobs"]
    assert context.job is not None
    publisher = _Publisher(
        context.additional_context["sessionmaker"],
        context.additional_context["telegram"],
        jobs,
        context.additional_context["rate_limiter"],
        context.additional_context["master_rate_limiter"],
        uuid.UUID(draft_id),
        send_timeout=timedelta(seconds=settings.publishing_send_timeout_seconds),
        rights_check_reuse=timedelta(seconds=settings.publishing_rights_check_reuse_seconds),
    )
    with log_context(draft_id=draft_id):
        # The press that starts publishing: nothing of the draft has been sent before.
        first_run = announce and context.job.attempts == 0
        if first_run:
            await publisher.show_progress()
        try:
            await publisher.post_auto_published()
            if not first_run:
                await publisher.settle_interrupted()
            while (claimed := await publisher.claim_next()) is not None:
                if isinstance(claimed, _Wait):
                    if claimed.seconds > settings.turn_wait_on_the_spot_seconds:
                        # Free the worker for other jobs; carry on when the limits allow.
                        await jobs.defer_publish(uuid.UUID(draft_id), in_seconds=claimed.seconds)
                        return
                    await asyncio.sleep(claimed.seconds)
                    continue
                await publisher.deliver(claimed, last_attempt=context.job.attempts >= MAX_RETRIES)
        except TelegramError as error:
            if error.retry_after is None:
                raise
            # Telegram says to wait: no failure, so it costs none of the job's retries.
            logger.info("rate limited by Telegram; carrying on in %s s", error.retry_after)
            await jobs.defer_publish(uuid.UUID(draft_id), in_seconds=error.retry_after)
            return
        if not await publisher.finish():
            # Another process may still be sending; look again once it must have finished.
            await jobs.defer_publish(
                uuid.UUID(draft_id), in_seconds=settings.publishing_send_timeout_seconds
            )


@dataclass(frozen=True)
class _Wait:
    """Every queued delivery must wait this long for the rate limits."""

    seconds: float


@dataclass(frozen=True)
class _Claimed:
    delivery_id: uuid.UUID
    # None when the operator removed the channel after approving the draft.
    channel: Channel | None
    content: ForwardedContent


@dataclass(frozen=True)
class _Result:
    status: DeliveryStatus
    last_error: str | None
    channel_name: str

    @property
    def line(self) -> str:
        if self.status == DeliveryStatus.SENT:
            return f"✓ {self.channel_name}"
        if self.status == DeliveryStatus.UNKNOWN:
            return f"? {self.channel_name}: {MAYBE_POSTED}"
        return f"✗ {self.channel_name}: {self.last_error}"


@dataclass
class _Publisher:
    sessionmaker: async_sessionmaker[AsyncSession]
    telegram: TelegramClient
    jobs: Jobs
    limiter: SendRateLimiter
    # The limits of master channels, where an auto-published draft is shown.
    master_limiter: SendRateLimiter
    draft_id: uuid.UUID
    send_timeout: timedelta
    # A channel whose rights check was fine this recently is not checked again.
    rights_check_reuse: timedelta
    # The post, read once for the job: it no longer changes once publishing has started
    # (an edit in the master channel counts only while the draft waits for a decision).
    _post: ForwardedContent | None = field(default=None, init=False)

    async def _content(self, db: AsyncSession) -> ForwardedContent | None:
        """The post as it is published. None if the draft is gone."""
        if self._post is None:
            self._post = await drafts.content_to_publish(db, self.draft_id)
        return self._post

    async def post_auto_published(self) -> None:
        """An auto-published draft is posted in the operator's master channel as its
        publishing starts, with "Publishing…" under it where the result line will go
        (ADR-0006). Each message is recorded once sent, so running again doesn't repeat
        it. Best effort: a master channel that refuses the post, or is at its limit,
        never holds up publishing, and the result is then sent with the post
        (`_report_auto_published`).
        Nothing for a draft recorded without a master channel."""
        async with self.sessionmaker() as db:
            # Every run of the job starts here: the post comes with this look at the
            # draft, once, and the deliveries are sent from it (`_content`).
            found = (
                await db.execute(
                    select(Draft, drafts.CONTENT_TO_PUBLISH)
                    .where(Draft.id == self.draft_id)
                    .options(*drafts.without_content())
                    .with_for_update(of=Draft)
                )
            ).one_or_none()
            draft = None if found is None else found[0]
            if found is not None and found[1] is not None:
                self._post = ForwardedContent.from_json(found[1])
            if (
                draft is None
                or draft.auto_published_from is None
                or not _in_master_channel(draft)
                or draft.summary_message_id is not None
            ):
                return
            content = await self._content(db)
            if content is None:
                return
            chat_id, user_id = draft.review_chat_id, draft.user_id
            assert chat_id is not None
            try:
                progress_turn_taken = False
                if not draft.preview_message_ids:
                    # No turn is booked: a master channel with others waiting for it is
                    # as good as full, and this draft does not wait for it. The post's
                    # turn and the line's under it are taken as one.
                    progress_turn_taken = True
                    await take_turn(
                        self.master_limiter,
                        chat_id,
                        max(1, len(content.media)) + 1,
                        patience=self.master_limiter.limits.channel_interval_seconds,
                    )
                    draft.preview_message_ids = await drafts.send_post(
                        self.telegram, chat_id, content
                    )
                    await db.commit()
                    await db.refresh(draft, with_for_update=True)
                total = await db.scalar(
                    select(func.count()).where(Delivery.draft_id == self.draft_id)
                )
                if progress_turn_taken:
                    await pause_within_a_turn(self.master_limiter, chat_id)
                else:
                    await take_turn(
                        self.master_limiter,
                        chat_id,
                        patience=self.master_limiter.limits.channel_interval_seconds,
                    )
                sent = await self.telegram.send_message(
                    chat_id, _progress(total or 0), link_preview=False
                )
                draft.summary_message_id = int(sent["message_id"])
                await db.commit()
            except MustWait:
                # The master channel is at its limit. Publishing goes on, and what is
                # still missing there is sent with the result (`_report_auto_published`).
                logger.info("master channel at its limit: auto-published post shown later")
                await db.rollback()
            except TelegramError as error:
                if error.is_transient:
                    raise
                logger.info("auto-published post not shown: %s", error.description)
                await db.rollback()
                # The bot can't post there any more: this draft is on its way out, the
                # next ones are held, and the operator is told.
                if await master_channel.record_refusal(db, user_id, chat_id, error):
                    await master_channel.alert_once(db, self.jobs, user_id)

    async def show_progress(self) -> None:
        """Replace the review buttons with "Publishing…" in the summary. Best effort: it
        never holds up the publishing itself."""
        async with self.sessionmaker() as db:
            draft = (
                await db.execute(
                    select(Draft.review_chat_id, Draft.summary_message_id).where(
                        Draft.id == self.draft_id
                    )
                )
            ).one_or_none()
            if draft is None or draft.summary_message_id is None:
                return
            total = await db.scalar(select(func.count()).where(Delivery.draft_id == self.draft_id))
        assert draft.review_chat_id is not None
        try:
            await self.telegram.edit_message_text(
                draft.review_chat_id, draft.summary_message_id, _progress(total or 0)
            )
        except TelegramError as error:
            logger.info("progress not shown: %s", error.description)

    async def settle_interrupted(self) -> None:
        """A delivery still `sending` long after it started was interrupted: its post may
        or may not have gone out, so it is never sent again."""
        async with self.sessionmaker() as db:
            await db.execute(
                update(Delivery)
                .where(
                    Delivery.draft_id == self.draft_id,
                    Delivery.status == DeliveryStatus.SENDING,
                    Delivery.claimed_at <= datetime.now(UTC) - self.send_timeout,
                )
                .values(status=DeliveryStatus.UNKNOWN, last_error="interrupted while sending")
            )
            await db.commit()

    async def claim_next(self) -> "_Claimed | _Wait | None":
        """Mark the queued delivery that may go soonest under the rate limits as sending,
        committed before anything is sent. When every queued delivery must wait, say how
        long; nothing is held meanwhile. (Publish jobs run side by side, so the turn seen
        free here may be gone when `deliver` comes to take it: it then waits for its own.)"""
        async with self.sessionmaker() as db:
            rows = (
                await db.execute(
                    select(Delivery, Channel)
                    .outerjoin(Channel, Channel.id == Delivery.channel_id)
                    .where(
                        Delivery.draft_id == self.draft_id,
                        Delivery.status == DeliveryStatus.QUEUED,
                    )
                    .order_by(Delivery.position)
                    .with_for_update(of=Delivery, skip_locked=True)
                )
            ).all()
            if not rows:
                return None
            content = await self._content(db)
            if content is None:
                # The draft is gone, and its deliveries with it.
                await db.rollback()
                return None
            items = max(1, len(content.media))

            def delay(channel: Channel | None) -> float:
                # A removed channel gets nothing, so it need not wait.
                return 0.0 if channel is None else self.limiter.delay(channel.chat_id, items)

            delivery, channel = min(((r[0], r[1]) for r in rows), key=lambda r: delay(r[1]))
            if (wait := delay(channel)) > 0:
                await db.rollback()
                return _Wait(wait)
            delivery.status = DeliveryStatus.SENDING
            delivery.claimed_at = datetime.now(UTC)
            delivery.attempts += 1
            await db.commit()
            return _Claimed(delivery.id, channel, content)

    async def deliver(self, claimed: _Claimed, *, last_attempt: bool) -> None:
        """Re-check the bot's rights (unless they were found fine a moment ago), then
        send. An error before anything was sent queues the delivery again and re-raises,
        so the job's retry runs it later."""
        if claimed.channel is None:
            await self._settle(claimed.delivery_id, DeliveryStatus.FAILED, CHANNEL_REMOVED)
            return
        chat_id = claimed.channel.chat_id
        try:
            if self._rights_checked_lately(claimed.channel):
                status = ChannelStatus.OK
            else:
                status = await channels.bot_status(self.telegram, chat_id)
                await self._record_channel_status(claimed.channel.id, status)
        except channels.TelegramUnavailable as unavailable:
            # Told to wait (429) is no failure: the job carries on after it, whatever
            # attempt this is.
            give_up = last_attempt and unavailable.error.retry_after is None
            await self._not_sent(claimed, unavailable.error.description, give_up)
            if give_up:
                return
            raise unavailable.error from None
        except Exception as error:
            await self._not_sent(claimed, repr(error), last_attempt=False)
            raise
        if status is not ChannelStatus.OK:
            await self._settle(claimed.delivery_id, DeliveryStatus.FAILED, CHANNEL_PROBLEM[status])
            return
        # Taken only once the post really goes out; a failed check costs no turn.
        if not await self._take_turn(claimed, chat_id):
            return
        try:
            message_ids = await drafts.send_post(self.telegram, chat_id, claimed.content)
        except TelegramError as error:
            if error.may_have_taken_effect:
                await self._settle(claimed.delivery_id, DeliveryStatus.UNKNOWN, error.description)
                return
            if (problem := channels.channel_problem_from(error)) is not None:
                # Permanent: fail at once and mark the channel, so the operator can fix it.
                await self._record_channel_status(claimed.channel.id, problem)
                await self._settle(
                    claimed.delivery_id, DeliveryStatus.FAILED, CHANNEL_PROBLEM[problem]
                )
                return
            give_up = last_attempt and error.retry_after is None
            await self._not_sent(claimed, error.description, give_up, error.is_transient)
            if error.is_transient and not give_up:
                raise
            return
        except Exception as error:
            logger.exception("unexpected error while sending")
            await self._settle(claimed.delivery_id, DeliveryStatus.UNKNOWN, repr(error))
            return
        await self._settle(claimed.delivery_id, DeliveryStatus.SENT, message_ids=message_ids)

    def _rights_checked_lately(self, channel: Channel) -> bool:
        """The channel was found fine recently enough not to ask Telegram again. If the
        bot lost its rights since, the post is refused and the channel marked then."""
        return (
            channel.status == ChannelStatus.OK
            and datetime.now(UTC) - channel.last_checked_at < self.rights_check_reuse
        )

    async def _take_turn(self, claimed: _Claimed, chat_id: int) -> bool:
        """Take the channel's turn for the claimed post, waiting for it if another publish
        job took the one `claim_next` saw free. False when the wait is a long one: the
        delivery is queued again (it was not attempted), for `claim_next` to say how long."""
        try:
            await take_turn(self.limiter, chat_id, max(1, len(claimed.content.media)))
        except MustWait:
            await self._unclaim(claimed)
            return False
        return True

    async def _unclaim(self, claimed: _Claimed) -> None:
        """Undo `claim_next` for a delivery nothing was attempted for."""
        async with self.sessionmaker() as db:
            await db.execute(
                update(Delivery)
                .where(Delivery.id == claimed.delivery_id)
                .values(status=DeliveryStatus.QUEUED, attempts=Delivery.attempts - 1)
            )
            await db.commit()

    async def finish(self) -> bool:
        """Once every delivery has finished: queue the result for the review summary and
        delete the draft with its deliveries. False while a delivery is still sending.
        No Telegram call is made while the draft is locked."""
        async with self.sessionmaker() as db:
            draft = await db.get(
                Draft, self.draft_id, with_for_update=True, options=drafts.without_content()
            )
            if draft is None:
                return True
            rows = (
                await db.execute(
                    select(Delivery.status, Delivery.last_error, Delivery.channel_name)
                    .where(Delivery.draft_id == self.draft_id)
                    .order_by(Delivery.position)
                )
            ).all()
            if any(r.status in (DeliveryStatus.QUEUED, DeliveryStatus.SENDING) for r in rows):
                return False
            results = [
                _Result(DeliveryStatus(r.status), r.last_error, r.channel_name) for r in rows
            ]
            outcome = _draft_outcome(results)
            if draft.auto_published_from is not None:
                # Auto-published, never shown: the operator gets the result now.
                await self._report_auto_published(db, draft, outcome, results)
            elif draft.summary_message_id is not None and draft.review_chat_id is not None:
                # Queued before the draft goes, and retried on its own: showing the
                # result never holds up deleting the draft.
                await self.jobs.defer_edit_message(
                    draft.review_chat_id, draft.summary_message_id, _report(outcome, results)
                )
            deal = await duplicates.settle(db, draft.id, duplicates.Outcome(outcome))
            await db.delete(draft)
            await db.commit()
            await duplicates.decided(self.jobs, deal)
        sent = sum(1 for r in results if r.status == DeliveryStatus.SENT)
        with log_context(status=outcome, sent=sent, channels=len(results)):
            logger.info("draft finished")
        return True

    async def _report_auto_published(
        self, db: AsyncSession, draft: Draft, outcome: DraftStatus, results: list[_Result]
    ) -> None:
        """Delivered everywhere: one result line. Otherwise the full result, as visible as
        a reviewed draft's (without buttons: the draft is finished).

        In the master channel it goes under the draft's post, in place of "Publishing…";
        if that was never sent (the channel refused it then), the post and the result are
        sent now. A draft recorded without a master channel was never shown: the operator
        chat gets the result line alone, or the post and the full result."""
        content = await self._content(db)
        assert content is not None
        if outcome == DraftStatus.PUBLISHED:
            text = (
                f"✅ Auto-published {_first_line(content)} from {draft.auto_published_from} "
                f"→ {len(results)}/{_channels(len(results))}"
            )
        else:
            text = _report(outcome, results)
        chat_id = draft.review_chat_id
        if draft.summary_message_id is not None and chat_id is not None:
            await self.jobs.defer_edit_message(chat_id, draft.summary_message_id, text)
        elif chat_id is not None and _in_master_channel(draft):
            await self.jobs.defer_auto_result(
                draft.id,
                chat_id,
                text,
                content=None if draft.preview_message_ids else content.to_json(),
            )
        elif outcome == DraftStatus.PUBLISHED:
            await self.jobs.defer_auto_result(draft.id, draft.operator_chat_id, text)
        else:
            await self.jobs.defer_auto_result(
                draft.id, draft.operator_chat_id, text, content=content.to_json()
            )

    async def _record_channel_status(self, channel_id: uuid.UUID, status: ChannelStatus) -> None:
        async with self.sessionmaker() as db:
            channel = await db.get(Channel, channel_id)
            if channel is not None:
                channels.record_status(channel, status)
                await db.commit()

    async def _not_sent(
        self, claimed: _Claimed, reason: str, last_attempt: bool, transient: bool = True
    ) -> None:
        """Nothing went out: queue it for the job's retry, unless retrying cannot help."""
        retry = transient and not last_attempt
        status = DeliveryStatus.QUEUED if retry else DeliveryStatus.FAILED
        await self._settle(claimed.delivery_id, status, reason)

    async def _settle(
        self,
        delivery_id: uuid.UUID,
        status: DeliveryStatus,
        error: str | None = None,
        *,
        message_ids: list[int] | None = None,
    ) -> None:
        values: dict[str, object] = {"status": status, "last_error": error}
        if message_ids is not None:
            values["message_ids"] = message_ids
        async with self.sessionmaker() as db:
            await db.execute(update(Delivery).where(Delivery.id == delivery_id).values(**values))
            await db.commit()


def _in_master_channel(draft: Draft) -> bool:
    """The draft is shown in the operator's master channel (not one from before master
    channels, whose review chat is the operator chat)."""
    return draft.review_chat_id is not None and draft.review_chat_id != draft.operator_chat_id


def _first_line(content: ForwardedContent, limit: int = 60) -> str:
    line = (content.text or "").strip().split("\n", 1)[0].strip()
    if not line:
        return "a post"
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


@tasks.task(name="auto_result", pass_context=True)
async def auto_result_job(
    context: procrastinate.JobContext,
    draft_id: str,
    chat_id: int,
    text: str,
    content: dict[str, Any] | None = None,
    turn_taken: bool = False,
) -> None:
    """Tell the operator how an auto-published draft went: with its preview first when
    `content` is given (`turn_taken`: the result line's turn in the chat was taken with
    that preview's). Once the preview is sent (or refused for good), the result goes
    on in a job of its own, so a retry doesn't send the preview again."""
    telegram: TelegramClient = context.additional_context["telegram"]
    jobs: Jobs = context.additional_context["jobs"]
    # A long wait for the chat's turn books it; the job's retry policy brings the job
    # back for it (MustWait).
    limiter: SendRateLimiter = context.additional_context["master_rate_limiter"]
    with log_context(draft_id=draft_id):
        if content is not None:
            post = ForwardedContent.from_json(content)
            # The post's turn and the result line's under it are taken as one.
            await take_turn(
                limiter, chat_id, max(1, len(post.media)) + 1, key=f"{draft_id}:result-post"
            )
            with telegram_tasks.permanent_errors_ignored("auto-publish preview not sent"):
                await drafts.send_post(telegram, chat_id, post)
            await jobs.defer_auto_result(
                uuid.UUID(draft_id), chat_id, text, step="result", turn_taken=True
            )
            return
        if turn_taken:
            await pause_within_a_turn(limiter, chat_id)
        else:
            await take_turn(limiter, chat_id, key=f"{draft_id}:result")
        with telegram_tasks.permanent_errors_ignored("auto-publish result not sent"):
            await telegram.send_message(chat_id, text, link_preview=False)


def _draft_outcome(results: list[_Result]) -> DraftStatus:
    statuses = {r.status for r in results}
    if statuses == {DeliveryStatus.SENT}:
        return DraftStatus.PUBLISHED
    if DeliveryStatus.SENT in statuses:
        return DraftStatus.PARTIALLY_PUBLISHED
    if statuses == {DeliveryStatus.FAILED}:
        return DraftStatus.FAILED
    return DraftStatus.UNCONFIRMED


def _channels(count: int) -> str:
    return f"{count} channel{'s' if count != 1 else ''}"


def _progress(total: int) -> str:
    return f"Publishing to {_channels(total)}…"


def _report(outcome: DraftStatus, results: list[_Result]) -> str:
    sent = sum(1 for r in results if r.status == DeliveryStatus.SENT)
    headline = {
        DraftStatus.PUBLISHED: f"Published to {_channels(len(results))} ✓",
        DraftStatus.PARTIALLY_PUBLISHED: f"Published to {sent} of {_channels(len(results))}",
        DraftStatus.FAILED: "Publishing failed",
        DraftStatus.UNCONFIRMED: "Couldn't confirm the post in any channel",
    }[outcome]
    return "\n".join([headline, *(r.line for r in results)])


def _name(title: str, username: str | None) -> str:
    return f"{title} (@{username})" if username else title
