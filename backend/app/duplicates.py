"""Duplicates (ADR-0008, ADR-0011, ADR-0014): a post picked up from a listened channel
that links to the same things as another post of the operator's that was decided within
the duplicate window: published, rejected, or being published right now. A post with
products is compared on its set of products (their product keys), whatever pages and
shops it also links; a post with none is compared on its set of pages and shops (Page
links and Shop links). A post that is only waiting makes nothing a Duplicate. A
Duplicate still becomes a draft in the master channel, but not a clean one: it waits for
the operator, with a note naming the decided post and what happened to it.

It is checked when a post's links are processed (`spot`) and again at the instant a
listened draft would auto-publish (`already_decided`); a draft that starts publishing
takes the deal (`take`). When a post is decided, the operator's other waiting drafts with
the same products get the note (`decided`, which queues `renote`).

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

import procrastinate
from sqlalchemy import and_, delete, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app import publishing_settings
from app.jobs import Jobs, tasks
from app.links.merchants import is_page_key, is_shop_key
from app.links.pipeline import LinkResult
from app.models import Draft, ListenedChannel, RememberedPost, User

logger = logging.getLogger(__name__)


class Outcome(StrEnum):
    """What became of a remembered post's draft. The final ones are DraftStatus's."""

    WAITING = "waiting"
    # Its draft started publishing, by a press or by itself: the deal is taken.
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    PARTIALLY_PUBLISHED = "partially_published"
    UNCONFIRMED = "unconfirmed"
    REJECTED = "rejected"
    FAILED = "failed"
    # A held draft dropped as older than the catch-up window: never shown to anyone.
    SKIPPED = "skipped"


# The operator, or auto-publishing for them, decided the deal. A waiting post decided
# nothing, and readers never saw a failed or skipped one: the next copy runs as a first.
_DECIDED = (
    Outcome.PUBLISHED,
    Outcome.PARTIALLY_PUBLISHED,
    Outcome.UNCONFIRMED,
    Outcome.REJECTED,
)

# The drafts a decision elsewhere can still put a note on. Literal: app.drafts imports
# too much to be imported here.
_WAITING_DRAFTS = ("converting", "held", "ready")

_NOTE_START = "Same products as "

_HAPPENED = {
    Outcome.PUBLISHED: "published at",
    Outcome.PARTIALLY_PUBLISHED: "published to some channels at",
    Outcome.UNCONFIRMED: "possibly published at",
    Outcome.REJECTED: "rejected at",
}

# A listened channel's title can be 255 characters; the note has to fit with it.
_SOURCE_LIMIT = 120


def fingerprint(links: Iterable[LinkResult]) -> str | None:
    """One value for what the post links to, whatever the order and however often each
    is linked: its set of products, or, for a post with no product, its set of pages and
    shops (ADR-0014). A page or shop beside a product adds nothing: channels attach the
    same campaign page, or the same shop, to different deals. None for a post with none
    of the three: it is neither checked nor remembered. Links without a product key
    (unresolved, other, removed) add nothing."""
    keys = {link.product_key for link in links if link.product_key}
    products = {key for key in keys if not is_page_key(key) and not is_shop_key(key)}
    compared = sorted(products or keys)
    if not compared:
        return None
    return hashlib.sha256("\n".join(compared).encode()).hexdigest()


async def spot(db: AsyncSession, draft: Draft, links: Iterable[LinkResult]) -> None:
    """Remember the products of a draft whose links were just processed, and if it is a
    listened post with the same ones as a post decided within the operator's duplicate
    window, mark it a Duplicate, with the note for its review summary. With the window
    switched off nothing is checked, and the post is still remembered.

    The caller holds the draft's row lock and commits."""
    mark = fingerprint(links)
    if mark is None:
        return
    source = None
    if draft.listened_channel_id is not None:
        source = await db.scalar(
            select(ListenedChannel.title).where(ListenedChannel.id == draft.listened_channel_id)
        )
        earlier = await _decided(db, draft.user_id, mark, draft.id)
        if earlier is not None:
            await _mark(db, draft, earlier)
    db.add(
        RememberedPost(
            user_id=draft.user_id,
            fingerprint=mark,
            draft_id=draft.id,
            source=source,
            arrived_at=draft.created_at,
        )
    )


async def already_decided(db: AsyncSession, draft: Draft) -> bool:
    """A listened draft is about to auto-publish: True, and it is marked a Duplicate with
    its note, if a post with the same products was decided since its links were
    processed, or is being published right now. A post forwarded by hand is never
    checked.

    The operator's row is locked until the caller commits, as `take` locks it, so of two
    drafts with the same products exactly one publishes. FOR NO KEY UPDATE: new drafts,
    which only reference the row, still go in."""
    if draft.listened_channel_id is None:
        return False
    mark = await _own_mark(db, draft.id)
    if mark is None:
        return False
    await _lock_operator(db, draft.user_id)
    earlier = await _decided(db, draft.user_id, mark, draft.id)
    if earlier is None:
        return False
    await _mark(db, draft, earlier)
    return True


async def take(db: AsyncSession, draft: Draft) -> "Deal | None":
    """The draft starts publishing, by a press or by itself: from now on a post with the
    same products is a Duplicate of it. Under the operator's row lock (see
    `already_decided`), in the caller's transaction. Returns what `decided` needs once
    that is committed."""
    found, deal = await _record(db, draft.id, Outcome.PUBLISHING)
    if found:
        # A press takes it here: a copy about to auto-publish waits for this commit.
        await _lock_operator(db, draft.user_id)
    return deal


async def settle(db: AsyncSession, draft_id: uuid.UUID, outcome: Outcome) -> "Deal | None":
    """The draft is finished: its remembered post takes the outcome. Called as the draft
    is deleted, in the same transaction. Returns what `decided` needs once that is
    committed."""
    _, deal = await _record(db, draft_id, outcome)
    return deal


async def _record(
    db: AsyncSession, draft_id: uuid.UUID, outcome: Outcome
) -> "tuple[bool, Deal | None]":
    """Give the draft's remembered post its outcome, now. Whether it has one (a draft
    with no products has none), and its deal if another post of it is still waiting with
    a draft: only then is there a note to bring up to date."""
    other = aliased(RememberedPost)
    others_wait = (
        exists()
        .where(
            other.user_id == RememberedPost.user_id,
            other.fingerprint == RememberedPost.fingerprint,
            other.outcome == Outcome.WAITING,
            other.draft_id.is_not(None),
            other.id != RememberedPost.id,
        )
        .correlate(RememberedPost)
    )
    row = (
        await db.execute(
            update(RememberedPost)
            .where(RememberedPost.draft_id == draft_id)
            .values(outcome=outcome, decided_at=datetime.now(UTC))
            .returning(RememberedPost.user_id, RememberedPost.fingerprint, others_wait)
        )
    ).first()
    if row is None:
        return False, None
    return True, Deal(row[0], row[1]) if row[2] else None


async def decided(jobs: Jobs, deal: "Deal | None") -> None:
    """A post of this deal was decided, or its publishing ended, while others of it wait:
    their drafts are to say so (`renote_job`). Call once that is
    committed. A job, not done here: such a draft can be locked for as long as a Telegram
    call takes, and a press isn't kept waiting for that."""
    if deal is not None:
        await jobs.defer_renote_duplicates(deal.user_id, deal.fingerprint)


@tasks.task(name="renote_duplicates", pass_context=True)
async def renote_job(context: procrastinate.JobContext, user_id: str, fingerprint: str) -> None:
    """Bring the duplicate notes of the operator's waiting drafts with these products up
    to date (`renote`)."""
    dependencies = context.additional_context
    sessionmaker: async_sessionmaker[AsyncSession] = dependencies["sessionmaker"]
    async with sessionmaker() as db:
        await renote(db, dependencies["jobs"], Deal(uuid.UUID(user_id), fingerprint))


async def renote(db: AsyncSession, jobs: Jobs, deal: "Deal") -> None:
    """Each of the operator's drafts with these products that is still waiting gets the
    note for the most recent decided post, or loses its note when there is none (the
    publishing failed everywhere). A listened draft is a Duplicate with the note and not
    without; a hand forward only carries the note. A summary already shown is redrawn.

    One draft at a time, without the operator's lock: the draft's own is taken first
    everywhere else. Commits."""
    draft_ids = list(
        await db.scalars(
            select(RememberedPost.draft_id).where(
                RememberedPost.user_id == deal.user_id,
                RememberedPost.fingerprint == deal.fingerprint,
                RememberedPost.outcome == Outcome.WAITING,
                RememberedPost.draft_id.is_not(None),
            )
        )
    )
    for draft_id in draft_ids:
        draft = await db.get(Draft, draft_id, with_for_update=True, populate_existing=True)
        if draft is None or draft.status not in _WAITING_DRAFTS:
            await db.rollback()
            continue
        before = (draft.review_note, draft.duplicate)
        earlier = await _decided(db, deal.user_id, deal.fingerprint, draft.id)
        if earlier is not None:
            await _mark(db, draft, earlier)
        elif await _window(db, deal.user_id) is not None:
            draft.review_note = _with_note(draft.review_note, None)
            draft.duplicate = False
        changed = before != (draft.review_note, draft.duplicate)
        # Whatever its status: a summary is sent a moment before its draft is ready, and
        # the redraw waits for the job that is showing the draft (the draft's job lock).
        shown = draft.summary_message_id is not None
        await db.commit()
        if changed and shown:
            await jobs.defer_redraw_summary(draft.id)


async def prune(sessionmaker: async_sessionmaker[AsyncSession], *, keep: timedelta) -> None:
    """Forget posts decided longer ago than any duplicate window can reach, and waiting
    ones that old whose draft is gone (from /tick). A waiting post whose draft still
    exists is kept, so that its decision is remembered."""
    cutoff = datetime.now(UTC) - keep
    async with sessionmaker() as db:
        await db.execute(
            delete(RememberedPost).where(
                or_(
                    RememberedPost.decided_at < cutoff,
                    and_(
                        RememberedPost.decided_at.is_(None),
                        RememberedPost.draft_id.is_(None),
                        RememberedPost.arrived_at < cutoff,
                    ),
                )
            )
        )
        await db.commit()


class Deal:
    """One operator's posts with the same products."""

    __slots__ = ("fingerprint", "user_id")

    def __init__(self, user_id: uuid.UUID, fingerprint: str) -> None:
        self.user_id = user_id
        self.fingerprint = fingerprint


async def _window(db: AsyncSession, user_id: uuid.UUID) -> timedelta | None:
    hours = (await publishing_settings.view(db, user_id)).duplicate_window_hours
    return None if hours is None else timedelta(hours=hours)


async def _lock_operator(db: AsyncSession, user_id: uuid.UUID) -> None:
    await db.execute(select(User.id).where(User.id == user_id).with_for_update(key_share=True))


async def _own_mark(db: AsyncSession, draft_id: uuid.UUID) -> str | None:
    """The fingerprint the draft was remembered with; None for one with no products."""
    return await db.scalar(
        select(RememberedPost.fingerprint).where(RememberedPost.draft_id == draft_id)
    )


async def _decided(
    db: AsyncSession, user_id: uuid.UUID, mark: str, own_draft_id: uuid.UUID
) -> RememberedPost | None:
    """The most recent post with these products, other than the draft's own, that is
    being published or was decided within the operator's duplicate window (which runs
    from the decision). None with the window switched off."""
    window = await _window(db, user_id)
    if window is None:
        return None
    # The app's clock: not the transaction's start, which may be before waiting for a lock.
    since = datetime.now(UTC) - window
    return await db.scalar(
        select(RememberedPost)
        .where(
            RememberedPost.user_id == user_id,
            RememberedPost.fingerprint == mark,
            or_(RememberedPost.draft_id.is_(None), RememberedPost.draft_id != own_draft_id),
            or_(
                RememberedPost.outcome == Outcome.PUBLISHING,
                and_(RememberedPost.outcome.in_(_DECIDED), RememberedPost.decided_at > since),
            ),
        )
        .order_by(RememberedPost.decided_at.desc(), RememberedPost.id)
        .limit(1)
        .execution_options(populate_existing=True)
    )


async def _mark(db: AsyncSession, draft: Draft, earlier: RememberedPost) -> None:
    """The note of `earlier` on the draft; a listened draft is a Duplicate with it."""
    timezone = await db.scalar(select(User.timezone).where(User.id == draft.user_id))
    note = _note(earlier, _zone(timezone), datetime.now(UTC))
    draft.review_note = _with_note(draft.review_note, note)
    if draft.listened_channel_id is not None:
        draft.duplicate = True
        logger.info("duplicate: same products as a post that was %s", earlier.outcome)


def _with_note(current: str | None, note: str | None) -> str | None:
    """The draft's review note with its duplicate line replaced by `note`, or taken out.
    Another line (the auto-publish limit's) stays, under it."""
    others = [
        line for line in (current or "").split("\n") if line and not line.startswith(_NOTE_START)
    ]
    return "\n".join([*([note] if note else []), *others]) or None


def _note(earlier: RememberedPost, zone: ZoneInfo, now: datetime) -> str:
    """ "Same products as a post from Deals BD, published at 10:05": the decided post's
    source, and when it was decided, in the operator's time, with the date unless that is
    today. While it is being published: "…, being published now"."""
    origin = f"a post from {earlier.source[:_SOURCE_LIMIT]}" if earlier.source else "your forward"
    outcome = Outcome(earlier.outcome)
    if outcome == Outcome.PUBLISHING:
        return f"{_NOTE_START}{origin}, being published now"
    when = (earlier.decided_at or earlier.arrived_at).astimezone(zone)
    clock = f"{when:%H:%M}"
    if when.date() != now.astimezone(zone).date():
        clock = f"{when.day} {when:%b}, {clock}"
    return f"{_NOTE_START}{origin}, {_HAPPENED[outcome]} {clock}"


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")
