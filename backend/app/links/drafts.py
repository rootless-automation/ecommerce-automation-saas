"""A draft's links: processed once, before its preview, and stored with it."""

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import defer

from app import duplicates
from app.drafts import DraftStatus
from app.links import pipeline
from app.links.content import replace_urls
from app.links.expander import LinkExpander
from app.links.merchants import MerchantAdapter
from app.links.pipeline import LinkResult, LinkStatus
from app.log import log_context
from app.models import Draft, LinkResultRow
from app.telegram.updates import ForwardedContent

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SkippedPost:
    """A post skipped whole, and its Freebie link (as expanded), when it has one."""

    reason: pipeline.Skip
    freebie_link: str | None


async def process_links(
    sessionmaker: async_sessionmaker[AsyncSession],
    draft_id: uuid.UUID,
    *,
    adapters: Sequence[MerchantAdapter],
    expander: LinkExpander,
) -> SkippedPost | None:
    """Process the links of a draft waiting for its preview, unless that is done already.
    Its products are then known: they are remembered, and a listened post with the same
    ones as a post from within their duplicate window is marked a Duplicate (app.duplicates).
    Expanding links takes network calls, so no row lock is held meanwhile.

    For a post to skip whole (`ProcessedPost.skip`), nothing is stored or remembered: why
    is returned, and the caller skips the post. A Freebie link beside a product or Page
    link was taken out, and is stored as such."""
    async with sessionmaker() as db:
        found = (
            await db.execute(
                select(
                    Draft.status,
                    Draft.processed_content.is_not(None).label("processed"),
                    Draft.forwarded_content,
                ).where(Draft.id == draft_id)
            )
        ).one_or_none()
        if found is None or found.status != DraftStatus.CONVERTING:
            return None
        if found.processed:
            return None
        forwarded = ForwardedContent.from_json(found.forwarded_content)
    processed = await pipeline.process(forwarded, adapters=adapters, expander=expander)
    if (skip := processed.skip) is not None:
        return SkippedPost(skip, processed.freebie_link)
    async with sessionmaker() as db:
        # Without the post as forwarded, read above; what is processed is not there yet.
        draft = await db.get(
            Draft,
            draft_id,
            with_for_update=True,
            options=[
                defer(Draft.forwarded_content, raiseload=True),
                defer(Draft.publishable_content, raiseload=True),
            ],
        )
        if draft is None or draft.status != DraftStatus.CONVERTING:
            return None
        if draft.processed_content is not None:
            # Another run of the job got there first.
            return None
        draft.processed_content = processed.content.to_json()
        db.add_all(
            LinkResultRow(draft_id=draft_id, position=position, **link.to_json())
            for position, link in enumerate(processed.links)
        )
        await duplicates.spot(db, draft, processed.links)
        await db.commit()
    with log_context(links=len(processed.links)):
        logger.info("links processed")
    return None


async def link_results(db: AsyncSession, draft_id: uuid.UUID) -> list[LinkResult]:
    rows = await db.scalars(
        select(LinkResultRow)
        .where(LinkResultRow.draft_id == draft_id)
        .order_by(LinkResultRow.position)
    )
    return [
        LinkResult.from_json({field: getattr(row, field) for field in LinkResult.FIELDS})
        for row in rows
    ]


def converted_content(draft: Draft, links: list[LinkResult]) -> ForwardedContent:
    """The processed post with each merchant product link put back as it will be
    published: the affiliate link, or the clean URL for a link without one."""
    processed = ForwardedContent.from_json(draft.processed_content or draft.forwarded_content)
    return replace_urls(
        processed,
        [(link.location, url) for link in links if (url := link.published_url) is not None],
    )


def has_failed_links(links: list[LinkResult]) -> bool:
    return any(link.status == LinkStatus.FAILED for link in links)


def has_removed_freebie_links(links: list[LinkResult]) -> bool:
    """Freebie links were taken out of the post: the draft is never clean (CONTEXT.md)."""
    return any(link.status == LinkStatus.FREEBIE for link in links)


async def retry_failed_links(db: AsyncSession, draft_id: uuid.UUID) -> int:
    """Make the draft's failed links wait to be converted again. Returns how many."""
    retried = await db.execute(
        update(LinkResultRow)
        .where(LinkResultRow.draft_id == draft_id, LinkResultRow.status == LinkStatus.FAILED)
        .values(status=LinkStatus.PENDING, error=None)
    )
    return int(getattr(retried, "rowcount", 0) or 0)


def publishable_content(draft: Draft) -> ForwardedContent:
    """The post as it will be published, once its links are converted."""
    return ForwardedContent.from_json(
        draft.publishable_content or draft.processed_content or draft.forwarded_content
    )
