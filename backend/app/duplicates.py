"""Duplicates (ADR-0008): a post picked up from a listened channel whose set of products
(their product keys; pages, from Page links, don't count) equals that of another post of
the operator's that arrived within the duplicate window. It still becomes a draft in the
master channel, but not a clean one: it waits for the operator, with a note naming the
earlier post and what happened to it.

Drafts are deleted once finished, so each post's products are remembered in a row of
their own (`RememberedPost`), which follows its draft to the outcome. Posts forwarded by
hand are remembered too, and never Duplicates themselves."""

import hashlib
import logging
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import publishing_settings
from app.links.merchants import is_page_key, is_shop_key
from app.links.pipeline import LinkResult
from app.models import Draft, ListenedChannel, RememberedPost, User

logger = logging.getLogger(__name__)


class Outcome(StrEnum):
    """What became of a remembered post's draft. The final ones are DraftStatus's."""

    WAITING = "waiting"
    PUBLISHED = "published"
    PARTIALLY_PUBLISHED = "partially_published"
    UNCONFIRMED = "unconfirmed"
    REJECTED = "rejected"
    FAILED = "failed"
    # A held draft dropped as older than the catch-up window: never shown to anyone.
    SKIPPED = "skipped"


# Readers never saw these, so the next copy runs as a first one.
_NOT_COUNTED = (Outcome.FAILED, Outcome.SKIPPED)

_HAPPENED = {
    Outcome.WAITING: "waiting since",
    Outcome.PUBLISHED: "published at",
    Outcome.PARTIALLY_PUBLISHED: "published to some channels at",
    Outcome.UNCONFIRMED: "possibly published at",
    Outcome.REJECTED: "rejected at",
}

# A listened channel's title can be 255 characters; the note has to fit with it.
_SOURCE_LIMIT = 120


def fingerprint(links: Iterable[LinkResult]) -> str | None:
    """One value for the post's set of products, whatever their order and however often
    each is linked. None for a post with no products: it is neither checked nor
    remembered. Links without a product key (unresolved, other, removed) add nothing, nor
    do Page links and Shop links: channels post the same campaign page, or the same shop,
    with different deals."""
    keys = sorted(
        {
            link.product_key
            for link in links
            if link.product_key
            and not is_page_key(link.product_key)
            and not is_shop_key(link.product_key)
        }
    )
    if not keys:
        return None
    return hashlib.sha256("\n".join(keys).encode()).hexdigest()


async def spot(db: AsyncSession, draft: Draft, links: Iterable[LinkResult]) -> None:
    """Remember the products of a draft whose links were just processed, and if it is a
    listened post with the same ones as a remembered post from within the operator's
    duplicate window, mark it a Duplicate, with the note for its review summary. The most
    recent such post is the one named, and one whose publishing failed doesn't count.
    With the window switched off nothing is checked, and the post is still remembered.

    The caller holds the draft's row lock and commits. The operator's row is locked until
    then, so of two posts with the same products exactly one is the first.
    FOR NO KEY UPDATE: new drafts, which only reference the row, still go in."""
    mark = fingerprint(links)
    if mark is None:
        return
    timezone = await db.scalar(
        select(User.timezone).where(User.id == draft.user_id).with_for_update(key_share=True)
    )
    # The app's clock: not the transaction's start, which may be before waiting for the lock.
    now = datetime.now(UTC)
    source = None
    if draft.listened_channel_id is not None:
        source = await db.scalar(
            select(ListenedChannel.title).where(ListenedChannel.id == draft.listened_channel_id)
        )
    hours = (await publishing_settings.view(db, draft.user_id)).duplicate_window_hours
    if draft.listened_channel_id is not None and hours is not None:
        window = timedelta(hours=hours)
        earlier = await db.scalar(
            select(RememberedPost)
            .where(
                RememberedPost.user_id == draft.user_id,
                RememberedPost.fingerprint == mark,
                RememberedPost.arrived_at > now - window,
                RememberedPost.outcome.not_in(_NOT_COUNTED),
            )
            .order_by(RememberedPost.arrived_at.desc(), RememberedPost.id)
            .limit(1)
        )
        if earlier is not None:
            draft.duplicate = True
            draft.review_note = _note(earlier, _zone(timezone), now)
            logger.info("duplicate: same products as a post that was %s", earlier.outcome)
    db.add(
        RememberedPost(
            user_id=draft.user_id,
            fingerprint=mark,
            draft_id=draft.id,
            source=source,
            arrived_at=draft.created_at,
        )
    )


async def settle(db: AsyncSession, draft_id: uuid.UUID, outcome: Outcome) -> None:
    """The draft is finished: its remembered post takes the outcome. Called as the draft
    is deleted, in the same transaction."""
    await db.execute(
        update(RememberedPost)
        .where(RememberedPost.draft_id == draft_id)
        .values(outcome=outcome, decided_at=datetime.now(UTC))
    )


async def prune(sessionmaker: async_sessionmaker[AsyncSession], *, keep: timedelta) -> None:
    """Forget posts older than any duplicate window can reach (from /tick)."""
    async with sessionmaker() as db:
        await db.execute(
            delete(RememberedPost).where(RememberedPost.arrived_at < datetime.now(UTC) - keep)
        )
        await db.commit()


def _note(earlier: RememberedPost, zone: ZoneInfo, now: datetime) -> str:
    """ "Same products as a post from Deals BD, published at 10:05": the earlier post's
    source, and when it was decided (when it arrived, while it waits), in the operator's
    time, with the date unless that is today."""
    origin = f"a post from {earlier.source[:_SOURCE_LIMIT]}" if earlier.source else "your forward"
    when = (earlier.decided_at or earlier.arrived_at).astimezone(zone)
    clock = f"{when:%H:%M}"
    if when.date() != now.astimezone(zone).date():
        clock = f"{when.day} {when:%b}, {clock}"
    return f"Same products as {origin}, {_HAPPENED[Outcome(earlier.outcome)]} {clock}"


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")
