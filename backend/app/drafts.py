"""Drafts: a forwarded post waiting for the operator's decision."""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import func, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer
from sqlalchemy.orm.interfaces import ORMOption

from app.models import Draft, TelegramUpdate
from app.publishing_settings import ApprovalMode
from app.telegram.client import TelegramClient
from app.telegram.updates import ForwardedContent

logger = logging.getLogger(__name__)


# What a draft row holds besides the post itself. The post is there up to three times (as
# forwarded, processed and publishable), and what the database sends counts against its
# plan (docs/research/database-egress-after-the-health-check-fix.md): a step that needs
# only where the draft stands loads it `without_content`, and one that publishes it reads
# the one copy it sends (`content_to_publish`).
_CONTENT = (Draft.forwarded_content, Draft.processed_content, Draft.publishable_content)
_STATE = tuple(
    column.key for column in Draft.__table__.columns if column.key not in {c.key for c in _CONTENT}
)


def without_content() -> list[ORMOption]:
    """Options that load a draft without its post. Reading the post from a draft loaded
    so raises."""
    return [defer(column, raiseload=True) for column in _CONTENT]


async def lock_again(session: AsyncSession, draft: Draft) -> None:
    """Take the draft's row lock again after a commit released it, and see where the
    draft stands now. The post is not read again: the caller has it."""
    await session.refresh(draft, attribute_names=_STATE, with_for_update=True)


# The draft's post as it is published, as one column: the publishable one, or what there
# is of it before its links are converted.
CONTENT_TO_PUBLISH = func.coalesce(
    Draft.publishable_content, Draft.processed_content, Draft.forwarded_content
)


async def content_to_publish(db: AsyncSession, draft_id: uuid.UUID) -> ForwardedContent | None:
    """The draft's post as it is published (CONTENT_TO_PUBLISH). None if the draft is
    gone."""
    content = await db.scalar(select(CONTENT_TO_PUBLISH).where(Draft.id == draft_id))
    return None if content is None else ForwardedContent.from_json(content)


class DraftStatus(StrEnum):
    # An album whose parts are still arriving.
    COLLECTING = "collecting"
    CONVERTING = "converting"
    # Converted, but not posted: the operator has no usable master channel (ADR-0006).
    HELD = "held"
    READY = "ready"
    PUBLISHING = "publishing"
    # Final states, logged as the draft is deleted.
    PUBLISHED = "published"
    PARTIALLY_PUBLISHED = "partially_published"
    FAILED = "failed"
    # No delivery is known to have gone out, but some may have.
    UNCONFIRMED = "unconfirmed"
    REJECTED = "rejected"


async def _claim_update(session: AsyncSession, update_id: int, dedup_window: timedelta) -> bool:
    """Claim a Telegram update ID; False if it is a redelivery. The insert only takes
    effect if the ID is new, or was last seen outside the window (Telegram reused it). A
    conflicting concurrent delivery waits on the primary key, so exactly one claims it."""
    claimed = await session.scalar(
        insert(TelegramUpdate)
        .values(update_id=update_id)
        .on_conflict_do_update(
            index_elements=[TelegramUpdate.update_id],
            set_={"received_at": func.now(), "draft_id": None},
            where=TelegramUpdate.received_at < func.now() - dedup_window,
        )
        .returning(TelegramUpdate.update_id)
    )
    return claimed is not None


async def _link_update(session: AsyncSession, update_id: int, draft_id: uuid.UUID) -> None:
    await session.execute(
        update(TelegramUpdate)
        .where(TelegramUpdate.update_id == update_id)
        .values(draft_id=draft_id)
    )


async def record_forward(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    update_id: int,
    operator_chat_id: int,
    content: ForwardedContent,
    dedup_window: timedelta,
    approval_mode: ApprovalMode,
    listened_channel_id: uuid.UUID | None = None,
) -> tuple[uuid.UUID, str] | None:
    """Store a forwarded post as a draft and return its ID and status.

    If Telegram redelivers the same update within `dedup_window`, no new draft is made
    and the existing draft is returned instead (None if it no longer exists).
    """
    if not await _claim_update(session, update_id, dedup_window):
        existing = (
            await session.execute(
                select(Draft.id, Draft.status)
                .join(TelegramUpdate, TelegramUpdate.draft_id == Draft.id)
                .where(TelegramUpdate.update_id == update_id, Draft.user_id == user_id)
            )
        ).one_or_none()
        await session.commit()
        return None if existing is None else (existing.id, existing.status)

    draft = Draft(
        user_id=user_id,
        operator_chat_id=operator_chat_id,
        forwarded_content=content.to_json(),
        status=DraftStatus.CONVERTING,
        listened_channel_id=listened_channel_id,
        approval_mode=approval_mode,
    )
    session.add(draft)
    await session.flush()
    await _link_update(session, update_id, draft.id)
    await session.commit()
    return draft.id, draft.status


async def record_album_part(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    update_id: int,
    operator_chat_id: int,
    media_group_id: str,
    message_id: int,
    content: ForwardedContent,
    dedup_window: timedelta,
    approval_mode: ApprovalMode,
    listened_channel_id: uuid.UUID | None = None,
) -> uuid.UUID | None:
    """Add one part of a forwarded album to the operator's collecting draft for its media
    group, made by the first part to arrive. Returns the draft's ID, or None for a
    redelivered part."""
    if not await _claim_update(session, update_id, dedup_window):
        await session.commit()
        return None
    collecting = (
        (Draft.user_id == user_id)
        & (Draft.media_group_id == media_group_id)
        & (Draft.status == DraftStatus.COLLECTING)
    )
    # Parts arrive concurrently: the partial unique index lets exactly one make the
    # draft, and the others wait for it, then add themselves under the row lock.
    created = await session.scalar(
        insert(Draft)
        .values(
            id=uuid.uuid4(),
            user_id=user_id,
            operator_chat_id=operator_chat_id,
            forwarded_content={},
            status=DraftStatus.COLLECTING,
            media_group_id=media_group_id,
            approval_mode=approval_mode,
        )
        .on_conflict_do_nothing(
            index_elements=[Draft.user_id, Draft.media_group_id],
            index_where=Draft.status == DraftStatus.COLLECTING,
        )
        .returning(Draft.id)
    )
    if created is not None and await session.scalar(
        select(Draft.id).where(
            Draft.user_id == user_id,
            Draft.media_group_id == media_group_id,
            Draft.status != DraftStatus.COLLECTING,
        )
    ):
        # The album was already closed (the hard limit passed): this part starts a
        # draft of its own.
        logger.warning("album part arrived after its album closed")
    # The parts so far stay in the database: this one is appended there, under the lock.
    draft = (
        await session.scalars(
            select(Draft)
            .where(collecting)
            .options(defer(Draft.album_parts, raiseload=True))
            .with_for_update()
        )
    ).one()
    part = {"message_id": message_id, "content": content.to_json()}
    await session.execute(
        update(Draft)
        .where(Draft.id == draft.id)
        .values(album_parts=Draft.album_parts.concat(literal([part], JSONB)))
    )
    draft.last_part_at = datetime.now(UTC)
    if listened_channel_id is not None and draft.listened_channel_id is None:
        # A listened part arriving after a part that wasn't matched: the album is listened.
        draft.listened_channel_id = listened_channel_id
        draft.approval_mode = approval_mode
    await _link_update(session, update_id, draft.id)
    await session.commit()
    return draft.id


# Telegram's limits on a post's text: as a caption (with media), and as a message.
CAPTION_LIMIT = 1024
TEXT_LIMIT = 4096


def fits_telegram(content: ForwardedContent) -> bool:
    """The post's text is within Telegram's limit (counted in UTF-16 units, as Telegram
    does): a longer one would be refused by every channel."""
    length = len((content.text or "").encode("utf-16-le")) // 2
    return length <= (CAPTION_LIMIT if content.media else TEXT_LIMIT)


async def send_post(telegram: TelegramClient, chat_id: int, content: ForwardedContent) -> list[int]:
    """Send a draft's post to a chat: for review, to the draft's review chat (the master
    channel), and as the published post to a destination channel. Returns the message IDs
    (several for an album)."""
    if len(content.media) > 1:
        sent_album = await telegram.send_media_group(
            chat_id, content.media, caption=content.text, caption_entities=content.entities
        )
        return [int(m["message_id"]) for m in sent_album]
    if content.media:
        [media] = content.media
        sent = await telegram.send_media(
            chat_id,
            kind=media.kind,
            file_id=media.file_id,
            caption=content.text,
            caption_entities=content.entities,
            reply_markup=content.reply_markup,
        )
    else:
        sent = await telegram.send_message(
            chat_id, content.text or "", content.entities, reply_markup=content.reply_markup
        )
    return [int(sent["message_id"])]


async def edit_post(
    telegram: TelegramClient, chat_id: int, message_ids: list[int], content: ForwardedContent
) -> None:
    """Show `content` in a post sent earlier with send_post (its media unchanged): the
    draft's post under review, after a retry converted more of its links."""
    first = message_ids[0]
    if content.media:
        # An album carries its caption on its first item, and no buttons.
        await telegram.edit_message_caption(
            chat_id,
            first,
            content.text,
            content.entities,
            reply_markup=None if len(content.media) > 1 else content.reply_markup,
        )
    else:
        await telegram.edit_message_text(
            chat_id, first, content.text or "", content.entities, reply_markup=content.reply_markup
        )
