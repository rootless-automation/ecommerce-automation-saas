"""Review where a draft is posted (the operator's master channel; the operator chat for
drafts shown there before master channels): the summary message under each post, its
buttons, and what pressing them does. A draft that can't be posted, because the operator
has no usable master channel, is held (app.master_channel)."""

import dataclasses
import logging
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import procrastinate
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import drafts, duplicates, master_channel, publishing, publishing_settings
from app.config import Settings
from app.jobs import Jobs, tasks
from app.links.conversion import Converter
from app.links.drafts import (
    SkippedPost,
    converted_content,
    has_failed_links,
    has_removed_freebie_links,
    link_results,
    process_links,
    retry_failed_links,
)
from app.links.merchants import MerchantAdapter, enabled_adapters
from app.links.pipeline import Skip
from app.links.summary import link_summary
from app.log import log_context
from app.models import Draft, ListenedChannel
from app.publishing_settings import ApprovalMode
from app.telegram import tasks as telegram_tasks
from app.telegram.client import TelegramClient, TelegramError
from app.telegram.rate_limit import (
    MustWait,
    SendRateLimiter,
    pause_within_a_turn,
    take_turn,
)
from app.telegram.updates import (
    ButtonPress,
    EditedPost,
    ForwardedContent,
    SourceChannel,
    forwarded_content,
)

logger = logging.getLogger(__name__)

PUBLISH = "publish"
PUBLISH_ANYWAY = "publish_anyway"
RETRY = "retry"
REJECT = "reject"

CONVERTING = "Converting…"
READY_SUMMARY = "Ready to publish to your destination channels."
FAILED_SUMMARY = (
    "Retry, or publish anyway: failed links go out with their clean URLs, which earn nothing."
)
HAND_EDITED = "✏️ Edited by hand: it will be published exactly as it is now."
SKIPPED = {
    Skip.ONLY_FREEBIE: "🎁 Skipped {post}: it has only a Freebie link.",
    Skip.NOTHING_LEFT: "Skipped {post}: nothing is left once its links are removed.",
}


def _button(text: str, action: str, draft_id: uuid.UUID) -> dict[str, str]:
    return {"text": text, "callback_data": f"{action}:{draft_id}"}


def review_buttons(draft_id: uuid.UUID, *, failed_links: bool = False) -> dict[str, Any]:
    """The inline keyboard of a ready draft. Each button carries "<action>:<draft id>"."""
    if failed_links:
        row = [
            _button("Retry", RETRY, draft_id),
            _button("Publish anyway", PUBLISH_ANYWAY, draft_id),
            _button("Reject", REJECT, draft_id),
        ]
    else:
        row = [_button("Publish now", PUBLISH, draft_id), _button("Reject", REJECT, draft_id)]
    return {"inline_keyboard": [row]}


def summary_text(link_lines: list[str], *, failed_links: bool) -> str:
    return "\n".join([*link_lines, FAILED_SUMMARY if failed_links else READY_SUMMARY])


async def send_summary(
    telegram: TelegramClient,
    limiter: SendRateLimiter,
    chat_id: int,
    draft_id: uuid.UUID,
    link_lines: list[str],
    *,
    failed_links: bool = False,
) -> int:
    """Send the summary with the review buttons, under the draft's post. Returns its
    message ID. Its turn in the chat was taken with the post's (`_show`), so that it
    follows the post at once: it only keeps the pause after it."""
    await pause_within_a_turn(limiter, chat_id)
    sent = await telegram.send_message(
        chat_id,
        summary_text(link_lines, failed_links=failed_links),
        reply_markup=review_buttons(draft_id, failed_links=failed_links),
        # The summary lists links; previews of them would only crowd the chat.
        link_preview=False,
    )
    return int(sent["message_id"])


# Retries follow the jobs' shared policy (app.jobs.TransientErrorRetry).
@tasks.task(name="send_preview", pass_context=True)
async def send_preview_job(
    context: procrastinate.JobContext, draft_id: str, turn_waits: int = 0
) -> None:
    """Convert a draft's links and show it for review: its preview and summary the first
    time, or both updated after a retry. A post with nothing to publish (only a Freebie
    link, or nothing left once its links are taken out) is skipped instead: its draft is
    deleted, with a note in the master channel.

    What it sends to the master channel keeps to Telegram's limits, as deliveries do.
    When the channel's turn is far off, the turn is booked, and the job lets go of its
    worker and comes back for it (`turn_waits`: how often it has): every step is recorded
    once done."""
    dependencies = context.additional_context
    sessionmaker: async_sessionmaker[AsyncSession] = dependencies["sessionmaker"]
    telegram: TelegramClient = dependencies["telegram"]
    settings: Settings = dependencies["settings"]
    limiter: SendRateLimiter = dependencies["master_rate_limiter"]
    jobs: Jobs = dependencies["jobs"]
    adapters = enabled_adapters(dependencies["merchant_http"])
    converter = Converter(
        sessionmaker,
        dependencies["vault"],
        dependencies["merchant_pacer"],
        timedelta(seconds=settings.affiliate_link_cache_seconds),
        jobs,
    )
    with log_context(draft_id=draft_id):
        try:
            # Before anything is shown: a skipped post shows nothing but its note.
            skipped = await process_links(
                sessionmaker,
                uuid.UUID(draft_id),
                adapters=adapters,
                expander=dependencies["link_expander"],
            )
            if skipped is not None:
                await _skip(sessionmaker, telegram, limiter, uuid.UUID(draft_id), skipped)
                return
            if not await _acknowledge(
                sessionmaker,
                telegram,
                limiter,
                uuid.UUID(draft_id),
                # Back after waiting for the channel's turn: it is past "Converting…".
                quiet=turn_waits > 0,
                quiet_above=settings.converting_message_max_waiting,
            ):
                logger.info("preview skipped, draft not waiting for a preview")
                return
            await converter.convert(uuid.UUID(draft_id), adapters)
            await _show_for_review(
                sessionmaker,
                telegram,
                limiter,
                jobs,
                uuid.UUID(draft_id),
                adapters,
                limit_window=timedelta(seconds=settings.auto_publish_limit_window_seconds),
            )
        except MustWait as wait:
            logger.info("master channel at its limit; back in about %.0f s", wait.seconds)
            await jobs.defer_send_preview_after_wait(
                uuid.UUID(draft_id), wait.seconds, turn_waits=turn_waits
            )


async def _skip(
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram: TelegramClient,
    limiter: SendRateLimiter,
    draft_id: uuid.UUID,
    skipped: SkippedPost,
) -> None:
    """Skip a post with nothing to publish (`pipeline.Skip`): its draft is deleted with
    nothing shown of it but a note in the master channel saying a post was skipped, from
    where and why, never with a Freebie link. The note is sent first, so that a job
    stopped in between sends it again and never not at all. Without a usable master
    channel it is dropped: a skipped post is not held."""
    async with sessionmaker() as db:
        draft = await db.get(Draft, draft_id, with_for_update=True)
        if (
            draft is None
            or draft.status != drafts.DraftStatus.CONVERTING
            or draft.processed_content is not None
        ):
            return
        source = ForwardedContent.from_json(draft.forwarded_content).source_channel
        with log_context(
            operator_id=draft.user_id,
            listened_channel_id=draft.listened_channel_id,
            source_chat_id=source.chat_id if source else None,
            reason=skipped.reason.value,
            link=skipped.freebie_link,
        ):
            if draft.review_chat_id is not None and draft.ack_message_id is not None:
                # Only a draft acknowledged before links were processed first has one.
                with telegram_tasks.permanent_errors_ignored("acknowledgement not deleted"):
                    await telegram.delete_message(draft.review_chat_id, draft.ack_message_id)
            chat_id = await _review_chat(db, draft)
            if chat_id is None:
                logger.info("no usable master channel: skip note dropped")
            else:
                await _send_skip_note(db, telegram, limiter, draft, chat_id, source, skipped)
            await db.delete(draft)
            await db.commit()
            logger.info("post skipped")


async def _send_skip_note(
    db: AsyncSession,
    telegram: TelegramClient,
    limiter: SendRateLimiter,
    draft: Draft,
    chat_id: int,
    source: SourceChannel | None,
    skipped: SkippedPost,
) -> None:
    """The note for a skipped post, in its turn in the master channel. A channel that
    refuses it because the bot can't post there is recorded so, and the note dropped."""
    title = await _listened_title(db, draft)
    post = f"a post from {title}" if title else "a post you forwarded"
    text = SKIPPED[skipped.reason].format(post=post)
    if source is not None and source.post_link is not None:
        text += f"\n{source.post_link}"
    await take_turn(limiter, chat_id, key=f"{draft.id}:skipped")
    try:
        await telegram.send_message(chat_id, text, link_preview=False)
    except TelegramError as error:
        if not await _master_channel_refused(
            db, draft.user_id, draft.operator_chat_id, chat_id, error
        ):
            raise
        logger.info("master channel refused the skip note: %s", error.description)


async def _review_chat(db: AsyncSession, draft: Draft) -> int | None:
    """Where the draft is reviewed: the chat it is in already, or the operator's usable
    master channel (None without one)."""
    return draft.review_chat_id or await master_channel.usable_chat_id(db, draft.user_id)


async def _master_channel_refused(
    db: AsyncSession, user_id: uuid.UUID, operator_chat_id: int, chat_id: int, error: TelegramError
) -> bool:
    """Whether the operator's master channel refused a message because the bot can't post
    there (recorded so; the caller commits). False for the operator chat and for any
    other refusal, which the caller raises."""
    return chat_id != operator_chat_id and await master_channel.record_refusal(
        db, user_id, chat_id, error
    )


async def resume_converting(
    sessionmaker: async_sessionmaker[AsyncSession], jobs: Jobs, *, stuck_after: timedelta
) -> None:
    """Queue conversion again for drafts left converting that long with nothing done to
    them: their job failed for good, or was lost. From /tick. Harmless when the job is still queued
    (it is not queued twice) or running (the second finds the draft done)."""
    async with sessionmaker() as db:
        # Marked as touched now, so a draft whose job keeps failing is tried again once
        # per `stuck_after`, not on every tick.
        draft_ids = list(
            await db.scalars(
                update(Draft)
                .where(
                    Draft.status == drafts.DraftStatus.CONVERTING,
                    Draft.updated_at <= datetime.now(UTC) - stuck_after,
                )
                .values(updated_at=func.now())
                .returning(Draft.id)
            )
        )
        await db.commit()
    for draft_id in draft_ids:
        await jobs.defer_send_preview(draft_id)
    if draft_ids:
        with log_context(drafts=len(draft_ids)):
            logger.info("resumed drafts left converting")


async def _acknowledge(
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram: TelegramClient,
    limiter: SendRateLimiter,
    draft_id: uuid.UUID,
    *,
    quiet: bool,
    quiet_above: int,
) -> bool:
    """Show that the draft is being worked on: a "Converting…" message in the master
    channel the first time (the draft is reviewed there from then on), or the summary
    saying so (without its buttons) on a retry. Without a usable master channel nothing is
    shown: the draft is held once it is converted. Nor when `quiet`, or more than `quiet_above` of
    the operator's drafts are converting (0: never), or the channel has no turn free
    soon: in a burst the message would only use up the channel's turns and hold the
    draft up, and the draft is shown as soon as it is ready. False when
    the draft is not waiting for that."""
    async with sessionmaker() as db:
        draft = await db.get(
            Draft, draft_id, with_for_update=True, options=drafts.without_content()
        )
        if draft is None or draft.status != drafts.DraftStatus.CONVERTING:
            return False
        if draft.summary_message_id is not None:
            assert draft.review_chat_id is not None
            with telegram_tasks.permanent_errors_ignored("summary not edited"):
                await telegram.edit_message_text(
                    draft.review_chat_id, draft.summary_message_id, CONVERTING
                )
        elif not draft.preview_message_ids and draft.ack_message_id is None:
            chat_id = await _review_chat(db, draft)
            if chat_id is None or quiet or await _many_converting(db, draft.user_id, quiet_above):
                return True
            try:
                # No turn is booked for it: said only while the channel has room, now or
                # after the pause between two messages.
                await take_turn(limiter, chat_id, patience=limiter.limits.channel_interval_seconds)
            except MustWait:
                logger.info("master channel busy: converting without saying so")
                return True
            try:
                sent = await telegram.send_message(chat_id, CONVERTING)
            except TelegramError as error:
                if not await _master_channel_refused(
                    db, draft.user_id, draft.operator_chat_id, chat_id, error
                ):
                    raise
                logger.info("master channel refused the acknowledgement: %s", error.description)
            else:
                draft.review_chat_id = chat_id
                draft.ack_message_id = int(sent["message_id"])
            await db.commit()
        return True


async def _many_converting(db: AsyncSession, user_id: uuid.UUID, quiet_above: int) -> bool:
    """Whether more than `quiet_above` of the operator's drafts are converting (0: no)."""
    if quiet_above <= 0:
        return False
    converting = await db.scalar(
        select(func.count()).where(
            Draft.user_id == user_id, Draft.status == drafts.DraftStatus.CONVERTING
        )
    )
    return (converting or 0) > quiet_above


async def _show_for_review(
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram: TelegramClient,
    limiter: SendRateLimiter,
    jobs: Jobs,
    draft_id: uuid.UUID,
    adapters: Sequence[MerchantAdapter],
    *,
    limit_window: timedelta,
) -> None:
    """Show the converted draft in the operator's master channel: its post, then the
    summary with the review buttons, and the draft is ready. Each step is recorded once
    done, so a retry of the job does not repeat it. A clean draft in auto mode publishes
    at once instead: the publisher shows it (`publishing.post_auto_published`). Without a
    usable master channel, or if it refuses the post because the bot can't post there,
    the draft is held."""
    async with sessionmaker() as session:
        draft = await session.get(Draft, draft_id, with_for_update=True)
        if draft is None or draft.status != drafts.DraftStatus.CONVERTING:
            return
        user_id, operator_chat_id = draft.user_id, draft.operator_chat_id
        if draft.review_chat_id is None:
            draft.review_chat_id = await master_channel.usable_chat_id(session, user_id)
        chat_id = draft.review_chat_id
        with log_context(operator_id=user_id):
            if chat_id is None:
                await _hold(session, jobs, draft)
                return
            try:
                await _show(
                    session,
                    telegram,
                    limiter,
                    jobs,
                    draft,
                    chat_id,
                    adapters,
                    limit_window=limit_window,
                )
            except TelegramError as error:
                await session.rollback()
                if not await _master_channel_refused(
                    session, user_id, operator_chat_id, chat_id, error
                ):
                    raise
                held = await session.get(Draft, draft_id, with_for_update=True)
                if held is None or held.status != drafts.DraftStatus.CONVERTING:
                    await session.commit()
                    return
                logger.info("master channel refused the draft: %s", error.description)
                await _hold(session, jobs, held)


async def _hold(session: AsyncSession, jobs: Jobs, draft: Draft) -> None:
    """Keep the converted draft until the operator has a usable master channel, with
    nothing of it shown, and tell them (once per outage). If they have one after all (the
    draft was in a channel that is no longer theirs, or theirs started working
    meanwhile), the draft goes on to be posted there. Commits."""
    draft.status = drafts.DraftStatus.HELD
    draft.review_chat_id = None
    draft.preview_message_ids = []
    draft.summary_message_id = None
    draft.ack_message_id = None
    user_id = draft.user_id
    await session.commit()
    if await master_channel.usable_chat_id(session, user_id) is not None:
        logger.info("draft held, and released to the master channel in use")
        await master_channel.release_held(session, jobs, user_id)
        return
    logger.info("draft held: no usable master channel")
    await master_channel.alert_once(session, jobs, user_id)


async def _show(
    session: AsyncSession,
    telegram: TelegramClient,
    limiter: SendRateLimiter,
    jobs: Jobs,
    draft: Draft,
    chat_id: int,
    adapters: Sequence[MerchantAdapter],
    *,
    limit_window: timedelta,
) -> None:
    """The body of `_show_for_review`, for a draft with a chat to be shown in."""
    links = await link_results(session, draft.id)
    content = converted_content(draft, links)
    failed = has_failed_links(links)
    if await _auto_publish(
        session,
        telegram,
        jobs,
        draft,
        content,
        failed=failed,
        freebie_removed=has_removed_freebie_links(links),
        limit_window=limit_window,
    ):
        return
    # Again: going to review after all may have rolled back the chat chosen just now.
    draft.review_chat_id = chat_id
    if not draft.preview_message_ids:
        # The post's turn and its summary's are taken as one, so that the summary never
        # trails its post by a queue's length.
        messages = max(1, len(content.media)) + (1 if draft.summary_message_id is None else 0)
        await take_turn(limiter, chat_id, messages, key=f"{draft.id}:post")
        draft.preview_message_ids = await drafts.send_post(telegram, chat_id, content)
        draft.publishable_content = content.to_json()
        await session.commit()
        logger.info("preview sent")
        # The commit released the row lock; take it again for the next step.
        await drafts.lock_again(session, draft)
    elif draft.publishable_content != content.to_json():
        with telegram_tasks.permanent_errors_ignored("preview not edited"):
            await drafts.edit_post(telegram, chat_id, draft.preview_message_ids, content)
        draft.publishable_content = content.to_json()
        await session.commit()
        logger.info("preview updated")
        await drafts.lock_again(session, draft)
    lines = [*await _heading(session, draft), *link_summary(links, adapters)]
    if draft.summary_message_id is not None and not await _edit_summary(
        telegram, draft, lines, failed_links=failed
    ):
        draft.summary_message_id = None
    if draft.summary_message_id is None:
        draft.summary_message_id = await send_summary(
            telegram,
            limiter,
            chat_id,
            draft.id,
            lines,
            failed_links=failed,
        )
        await session.commit()
        await drafts.lock_again(session, draft)
    if draft.ack_message_id is not None:
        # The preview and summary take the acknowledgement's place.
        with telegram_tasks.permanent_errors_ignored("acknowledgement not deleted"):
            await telegram.delete_message(chat_id, draft.ack_message_id)
        draft.ack_message_id = None
    draft.status = drafts.DraftStatus.READY
    await session.commit()
    with log_context(failed_links=failed):
        logger.info("review summary sent")


async def _auto_publish(
    session: AsyncSession,
    telegram: TelegramClient,
    jobs: Jobs,
    draft: Draft,
    content: ForwardedContent,
    *,
    failed: bool,
    freebie_removed: bool,
    limit_window: timedelta,
) -> bool:
    """Publish a draft at once, with no preview or review, if it is in auto mode and
    clean: no failed links, within Telegram's limits, not a Duplicate (its note says
    of what), and no Freebie link taken out (its summary line says so); and under the operator's
    auto-publish limit (over it, the draft is Manual, with a note). Only before it was
    ever shown (a draft retried from review stays in review). False when it goes to
    review.

    Whether it is a Duplicate is asked again here (ADR-0011): a post with the same
    products may have been decided, or have started publishing, since its links were
    processed. From that check until publishing starts the operator's row stays locked,
    so of several copies one publishes."""
    if (
        draft.approval_mode != ApprovalMode.AUTO_WHEN_CLEAN
        or failed
        or freebie_removed
        or not drafts.fits_telegram(content)
        or draft.duplicate
        or draft.preview_message_ids
        or draft.summary_message_id is not None
    ):
        return False
    draft.publishable_content = content.to_json()
    if not await publishing.has_channels(session, draft.user_id):
        logger.info("auto mode, but no destination channels: shown for review")
        return False
    if await duplicates.already_decided(session, draft):
        # Committed now, as below: before a slot of the limit is taken.
        await session.commit()
        await session.refresh(draft, with_for_update=True)
        logger.info("its products were decided meanwhile: shown for review")
        return False
    reached = await publishing_settings.take_auto_publish_slot(
        session, draft.user_id, window=limit_window
    )
    if reached is not None:
        draft.approval_mode = ApprovalMode.MANUAL
        limit_note = f"Auto-publish limit reached ({reached.limit}/h)"
        # Under the duplicate note of a hand forward, which doesn't hold it.
        draft.review_note = "\n".join(filter(None, [draft.review_note, limit_note]))
        # Committed now: the operator's lock isn't held while the preview is sent.
        await session.commit()
        await session.refresh(draft, with_for_update=True)
        logger.info("auto-publish limit reached: shown for review")
        return False
    if not await publishing.start(session, draft):
        # The channels went meanwhile: no slot taken, and the draft goes to review.
        await session.rollback()
        await session.refresh(draft, with_for_update=True)
        logger.info("auto mode, but no destination channels: shown for review")
        return False
    deal = await duplicates.take(session, draft)
    title = await _listened_title(session, draft)
    draft.auto_published_from = title if title is not None else "your forward"
    if draft.ack_message_id is not None:
        # The publisher shows the draft from here on: its post and result line in the
        # master channel, or a result line alone for a draft recorded without one.
        assert draft.review_chat_id is not None
        with telegram_tasks.permanent_errors_ignored("acknowledgement not deleted"):
            await telegram.delete_message(draft.review_chat_id, draft.ack_message_id)
        draft.ack_message_id = None
    await session.commit()
    # If this is lost, startup and /tick queue publishing again (resume_interrupted).
    await jobs.defer_publish(draft.id)
    await duplicates.decided(jobs, deal)
    logger.info("auto-publishing")
    return True


async def _heading(session: AsyncSession, draft: Draft) -> list[str]:
    """The lines a review summary starts with: why an auto draft waits, and where the
    draft came from."""
    return [
        *([draft.review_note] if draft.review_note else []),
        *await _picked_up_from(session, draft),
    ]


async def _picked_up_from(session: AsyncSession, draft: Draft) -> list[str]:
    """ "From ‹listened channel›" for a draft the listener picked up; nothing otherwise."""
    title = await _listened_title(session, draft)
    return [f"From {title}"] if title else []


async def _listened_title(session: AsyncSession, draft: Draft) -> str | None:
    if draft.listened_channel_id is None:
        return None
    return await session.scalar(
        select(ListenedChannel.title).where(
            ListenedChannel.id == draft.listened_channel_id,
            ListenedChannel.user_id == draft.user_id,
        )
    )


async def _edit_summary(
    telegram: TelegramClient, draft: Draft, lines: list[str], *, failed_links: bool
) -> bool:
    """Show the result in the existing summary; False if Telegram refuses for good (the
    operator deleted it), so a new one is sent."""
    assert draft.summary_message_id is not None and draft.review_chat_id is not None
    try:
        await telegram.edit_message_text(
            draft.review_chat_id,
            draft.summary_message_id,
            summary_text(lines, failed_links=failed_links),
            reply_markup=review_buttons(draft.id, failed_links=failed_links),
            link_preview=False,
        )
    except TelegramError as error:
        if error.is_transient:
            raise
        logger.info("summary not edited: %s", error.description)
        return False
    return True


# Short notices shown to the presser (Telegram shows at most 200 characters).
GONE = "This draft is no longer available."
NOT_READY = "This draft isn't ready yet."
ALREADY_PUBLISHING = "This draft is already being published."
NO_CHANNELS = "Register a destination channel in the portal first."
PUBLISHING_NOTICE = "Publishing…"
REJECTED_NOTICE = "Rejected."
RETRYING_NOTICE = "Retrying…"
NOTHING_TO_RETRY = "Nothing to retry."
REJECTED_SUMMARY = "Rejected. The draft was deleted."


async def handle_press(db: AsyncSession, jobs: Jobs, press: ButtonPress) -> None:
    """Act on a review button. Whoever pressed it is not checked: anyone who can see the
    draft where it is reviewed can decide it, for its operator (ADR-0010). The draft must
    still be ready; otherwise nothing changes and the presser gets a short notice."""
    notice = await _act(db, jobs, press)
    await jobs.defer_answer_button(press.callback_query_id, notice)


async def _act(db: AsyncSession, jobs: Jobs, press: ButtonPress) -> str:
    action, _, raw_id = press.data.partition(":")
    try:
        draft_id = uuid.UUID(raw_id)
    except ValueError:
        return GONE
    if action not in (PUBLISH, PUBLISH_ANYWAY, RETRY, REJECT):
        return GONE
    # Lock the draft so two presses (a double tap) are decided one after the other.
    draft = await db.get(Draft, draft_id, with_for_update=True, options=drafts.without_content())
    if draft is None:
        await db.rollback()
        return GONE
    if (status := draft.status) != drafts.DraftStatus.READY:
        await db.rollback()
        return ALREADY_PUBLISHING if status == drafts.DraftStatus.PUBLISHING else NOT_READY
    with log_context(operator_id=draft.user_id, draft_id=draft.id):
        if action in (PUBLISH, PUBLISH_ANYWAY):
            # Publish anyway publishes the draft as previewed: failed links clean.
            if not await publishing.start(db, draft):
                await db.rollback()
                return NO_CHANNELS
            deal = await duplicates.take(db, draft)
            await db.commit()
            await jobs.defer_publish(draft.id, announce=True)
            await duplicates.decided(jobs, deal)
            logger.info("publish approved")
            return PUBLISHING_NOTICE
        if action == RETRY:
            # A hand-edited draft goes out as edited: retrying would rewrite the post.
            if draft.hand_edited or not await retry_failed_links(db, draft.id):
                await db.rollback()
                return NOTHING_TO_RETRY
            draft.status = drafts.DraftStatus.CONVERTING
            await db.commit()
            await jobs.defer_send_preview(draft.id)
            logger.info("retry requested")
            return RETRYING_NOTICE
        chat_id, summary_message_id = draft.review_chat_id, draft.summary_message_id
        deal = await duplicates.settle(db, draft.id, duplicates.Outcome.REJECTED)
        await db.delete(draft)
        await db.commit()
        if summary_message_id is not None and chat_id is not None:
            await jobs.defer_edit_message(chat_id, summary_message_id, REJECTED_SUMMARY)
        await duplicates.decided(jobs, deal)
        with log_context(status=drafts.DraftStatus.REJECTED):
            logger.info("draft finished")
        return REJECTED_NOTICE


async def handle_edit(db: AsyncSession, jobs: Jobs, edited: EditedPost) -> None:
    """Someone edited a post in a channel. If it is the post of a draft waiting for a
    decision in its master channel, the draft will be published as edited (ADR-0006):
    its text, formatting and media as they are now, with no link converted again and
    nothing re-applied. It becomes a hand-edited draft, whose failed links are no longer
    retried. Any other edit is ignored: of a draft being converted, published or gone, of
    another message, or one that changes nothing (the bot's own redraw after a retry).

    Telegram doesn't say who edited: whoever may edit posts in the master channel can.
    Publishing still takes the operator's press."""
    draft = await db.scalar(
        select(Draft)
        .where(
            Draft.review_chat_id == edited.chat_id,
            Draft.review_chat_id != Draft.operator_chat_id,
            Draft.preview_message_ids.contains([edited.message_id]),
        )
        .with_for_update()
    )
    if draft is None or draft.status != drafts.DraftStatus.READY:
        await db.rollback()
        return
    current = ForwardedContent.from_json(
        draft.publishable_content or draft.processed_content or draft.forwarded_content
    )
    now = _as_edited(current, draft.preview_message_ids.index(edited.message_id), edited)
    if now is None or _same_post(current, now):
        await db.rollback()
        return
    draft.publishable_content = now.to_json()
    draft.hand_edited = True
    draft_id, user_id = draft.id, draft.user_id
    await db.commit()
    await jobs.defer_redraw_summary(draft_id)
    with log_context(operator_id=user_id, draft_id=draft_id):
        logger.info("draft edited by hand in the master channel")


def _as_edited(current: ForwardedContent, item: int, edited: EditedPost) -> ForwardedContent | None:
    """The draft's content with one of its messages as it is after the edit: the whole
    post, or item `item` of an album. None when the message has nothing the system can
    publish. URL buttons can't be edited by a person, so the draft's stay."""
    as_it_is = forwarded_content(edited.message)
    if as_it_is is None:
        return None
    if len(current.media) <= 1:
        return dataclasses.replace(
            current, text=as_it_is.text, entities=as_it_is.entities, media=as_it_is.media
        )
    # An album: this item's photo or video may have been replaced. Its caption is the
    # album's only if this is the first item, where an album carries it.
    media = list(current.media)
    if as_it_is.media:
        media[item] = as_it_is.media[0]
    if item == 0:
        return dataclasses.replace(
            current, text=as_it_is.text, entities=as_it_is.entities, media=tuple(media)
        )
    return dataclasses.replace(current, media=tuple(media))


def _same_post(a: ForwardedContent, b: ForwardedContent) -> bool:
    """Whether two versions of a post read the same: text, formatting and media (Telegram
    may list a post's formatting in another order, or with more detail, than it was sent)."""

    def formatting(content: ForwardedContent) -> list[tuple[Any, ...]]:
        return sorted(
            (e.get("offset"), e.get("length"), e.get("type"), e.get("url") or "")
            for e in content.entities
        )

    return (
        (a.text or "") == (b.text or "") and a.media == b.media and formatting(a) == formatting(b)
    )


@tasks.task(name="redraw_summary", pass_context=True)
async def redraw_summary_job(context: procrastinate.JobContext, draft_id: str) -> None:
    """Show a waiting draft's review summary as it stands now: under a hand-edited
    draft's post that it was edited, with Publish now and Reject (its failed-link choices
    no longer apply); under any other, its note as it is now (a post with the same
    products was decided, app.duplicates.renote) above its links, buttons unchanged."""
    dependencies = context.additional_context
    sessionmaker: async_sessionmaker[AsyncSession] = dependencies["sessionmaker"]
    telegram: TelegramClient = dependencies["telegram"]
    async with sessionmaker() as db:
        draft = await db.get(
            Draft, uuid.UUID(draft_id), with_for_update=True, options=drafts.without_content()
        )
        if (
            draft is None
            or draft.status != drafts.DraftStatus.READY
            or draft.summary_message_id is None
        ):
            return
        with log_context(operator_id=draft.user_id, draft_id=draft_id):
            if draft.hand_edited:
                lines = [*await _heading(db, draft), HAND_EDITED]
                await _edit_summary(telegram, draft, lines, failed_links=False)
                return
            links = await link_results(db, draft.id)
            adapters = enabled_adapters(dependencies["merchant_http"])
            lines = [*await _heading(db, draft), *link_summary(links, adapters)]
            await _edit_summary(telegram, draft, lines, failed_links=has_failed_links(links))
