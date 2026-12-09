"""Album assembly: the parts of a forwarded album become one draft once they stop
arriving."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

import procrastinate
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import drafts
from app.config import Settings
from app.drafts import DraftStatus
from app.jobs import Jobs, tasks
from app.log import log_context
from app.models import Draft
from app.publishing_settings import ApprovalMode
from app.telegram.updates import ForwardedContent, IncomingMessage

logger = logging.getLogger(__name__)


async def receive_part(
    db: AsyncSession,
    jobs: Jobs,
    settings: Settings,
    *,
    user_id: uuid.UUID,
    incoming: IncomingMessage,
    media_group_id: str,
    content: ForwardedContent,
    operator_chat_id: int,
    approval_mode: ApprovalMode,
    listened_channel_id: uuid.UUID | None = None,
) -> None:
    """Add a forwarded album part to its draft, and have the album closed once its parts
    stop arriving."""
    draft_id = await drafts.record_album_part(
        db,
        user_id=user_id,
        update_id=incoming.update_id,
        operator_chat_id=operator_chat_id,
        media_group_id=media_group_id,
        message_id=int(incoming.message["message_id"]),
        content=content,
        dedup_window=timedelta(seconds=settings.telegram_update_dedup_window_seconds),
        listened_channel_id=listened_channel_id,
        approval_mode=approval_mode,
    )
    if draft_id is None:
        logger.info("ignored redelivered album part")
        return
    await jobs.defer_flush_album(draft_id, in_seconds=settings.album_quiet_seconds)
    with log_context(draft_id=draft_id):
        logger.info("album part recorded")


@tasks.task(name="flush_album", pass_context=True)
async def flush_album_job(context: procrastinate.JobContext, draft_id: str) -> None:
    """Turn a collecting album into a draft waiting for its preview, once no part has
    arrived for the quiet period or the first part is old enough. Until then, look again
    when it would be."""
    settings: Settings = context.additional_context["settings"]
    sessionmaker: async_sessionmaker[AsyncSession] = context.additional_context["sessionmaker"]
    jobs: Jobs = context.additional_context["jobs"]
    with log_context(draft_id=draft_id):
        async with sessionmaker() as db:
            draft = await db.get(Draft, uuid.UUID(draft_id), with_for_update=True)
            if draft is None or draft.status != DraftStatus.COLLECTING:
                return
            assert draft.last_part_at is not None
            due = min(
                draft.last_part_at + timedelta(seconds=settings.album_quiet_seconds),
                draft.created_at + timedelta(seconds=settings.album_max_wait_seconds),
            )
            wait = (due - datetime.now(UTC)).total_seconds()
            if wait > 0:
                await db.rollback()
                await jobs.defer_flush_album(uuid.UUID(draft_id), in_seconds=wait)
                return
            parts = [
                (int(p["message_id"]), ForwardedContent.from_json(p["content"]))
                for p in draft.album_parts
            ]
            by_hand = draft.listened_channel_id is None
            draft.forwarded_content = ForwardedContent.album(parts).to_json()
            draft.album_parts = []
            draft.status = DraftStatus.CONVERTING
            await db.commit()
            with log_context(parts=len(parts)):
                logger.info("album assembled")
        await jobs.defer_send_preview(
            uuid.UUID(draft_id),
            # A listened album's parts are in the listener's chat with the bot, not the
            # operator's.
            forwarded_message_id=min(message_id for message_id, _ in parts) if by_hand else None,
        )
