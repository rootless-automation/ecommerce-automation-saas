"""Converting a draft's merchant links into the operator's affiliate links: from the
operator's cache when the product was converted recently, otherwise with the merchant's
link generator through the operator's merchant connection."""

import asyncio
import logging
import random
import time
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import connections
from app.drafts import DraftStatus
from app.jobs import Jobs
from app.links.merchants import (
    ConnectionExpired,
    Credentials,
    CredentialsChange,
    GenerationFailed,
    MerchantAdapter,
    Product,
)
from app.links.pipeline import LinkStatus
from app.log import log_context
from app.models import AffiliateLinkCache, Draft, LinkResultRow
from app.vault import Vault, VaultError, VaultLocked

logger = logging.getLogger(__name__)

# Why a link failed, as the review summary shows it.
CONNECTION_EXPIRED = "connection expired"
UNEXPECTED_ERROR = "something went wrong. Please try again."


def _not_connected(adapter: MerchantAdapter) -> str:
    paste = adapter.credential_form.paste
    return f"{adapter.name} isn't connected. Paste your {paste} in the portal."


def _unreadable(adapter: MerchantAdapter) -> str:
    paste = adapter.credential_form.paste
    return f"Your {adapter.name} connection can't be read. Paste your {paste} in the portal again."


def _not_enabled(merchant: str) -> str:
    return f"{merchant} links aren't converted any more."


class MerchantPacer:
    """Spaces each operator's calls to a merchant by a random gap, so that they look like
    a person working and not a flood. One per process: every draft's calls share it."""

    def __init__(self, min_gap_seconds: float, max_gap_seconds: float) -> None:
        self._gap = (min_gap_seconds, max_gap_seconds)
        self._last: dict[tuple[uuid.UUID, str], float] = {}
        # How many links each operator has had made by a merchant, in this process.
        self._made: defaultdict[tuple[uuid.UUID, str], int] = defaultdict(int)
        self._locks: defaultdict[tuple[uuid.UUID, str], asyncio.Lock] = defaultdict(asyncio.Lock)

    @asynccontextmanager
    async def turn(self, user_id: uuid.UUID, merchant: str) -> AsyncIterator["_Turn"]:
        """The operator's turn with the merchant: one draft has it at a time. Inside it,
        `wait_for_gap`, call the merchant, then `call_ended`. A turn given up without a
        call (the link turned out to be known) costs the next one no gap."""
        key = (user_id, merchant)
        async with self._locks[key]:
            turn = _Turn(self._last.get(key), self._gap, self._made[key])
            try:
                yield turn
            finally:
                if turn.last_call is not None:
                    self._last[key] = turn.last_call
                self._made[key] = turn.made

    def made(self, user_id: uuid.UUID, merchant: str) -> int:
        """How many links the operator has had made by the merchant so far. Unchanged
        since a draft looked in the operator's cache, the cache holds nothing new."""
        return self._made[(user_id, merchant)]


class _Turn:
    """One turn of an operator with a merchant (MerchantPacer.turn)."""

    def __init__(self, last_call: float | None, gap: tuple[float, float], made: int) -> None:
        # When the operator's latest call to the merchant ended (monotonic), if any.
        self.last_call = last_call
        self._gap = gap
        # MerchantPacer.made, as it stands in this turn.
        self.made = made

    async def wait_for_gap(self) -> None:
        """Wait until the operator may call the merchant again."""
        if self.last_call is not None:
            wait = self.last_call + random.uniform(*self._gap) - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)

    def call_ended(self) -> None:
        """The call to the merchant has ended, answered or not: the gap starts now."""
        self.last_call = time.monotonic()

    def link_made(self) -> None:
        """The call made a link, now in the operator's cache."""
        self.made += 1


@dataclass(frozen=True)
class _Link:
    id: uuid.UUID
    merchant: str
    product: Product


@dataclass(frozen=True)
class Converter:
    sessionmaker: async_sessionmaker[AsyncSession]
    vault: Vault
    pacer: MerchantPacer
    cache_lifetime: timedelta
    # Where the alert of a connection found expired is queued.
    jobs: Jobs

    async def convert(self, draft_id: uuid.UUID, adapters: Sequence[MerchantAdapter]) -> None:
        """Convert the draft's links waiting to be converted. Each result is recorded as
        it comes, so a re-run picks up where this one stopped. No transaction stays open
        during calls to merchants."""
        async with self.sessionmaker() as db:
            draft = (
                await db.execute(select(Draft.status, Draft.user_id).where(Draft.id == draft_id))
            ).one_or_none()
            if draft is None or draft.status != DraftStatus.CONVERTING:
                return
            user_id = draft.user_id
            rows = await db.scalars(
                select(LinkResultRow)
                .where(
                    LinkResultRow.draft_id == draft_id,
                    LinkResultRow.status == LinkStatus.PENDING,
                )
                .order_by(LinkResultRow.position)
            )
            pending = [
                _Link(
                    row.id, row.merchant or "", Product(row.product_key or "", row.clean_url or "")
                )
                for row in rows
            ]
        by_merchant: dict[str, list[_Link]] = defaultdict(list)
        for link in pending:
            by_merchant[link.merchant].append(link)
        for merchant, links in by_merchant.items():
            adapter = next((a for a in adapters if a.id == merchant), None)
            with log_context(merchant=merchant):
                if adapter is None:
                    for link in links:
                        await self.fail(link, _not_enabled(merchant))
                    continue
                run = _MerchantRun(self, user_id, adapter)
                await run.convert(links)
                # What a change to the pacing is judged by: how many links needed the
                # merchant, and how long the draft waited for its turns with it.
                with log_context(
                    from_cache=run.from_cache,
                    generated=run.generated,
                    failed=len(links) - run.from_cache - run.generated,
                    waited_seconds=round(run.waited_seconds, 1),
                ):
                    logger.info("links converted")

    async def fail(self, link: _Link, reason: str) -> None:
        await self.record(link, LinkStatus.FAILED, error=reason)

    async def record(
        self,
        link: _Link,
        status: LinkStatus,
        *,
        affiliate_url: str | None = None,
        error: str | None = None,
        cache_for: uuid.UUID | None = None,
    ) -> None:
        """Record a link's result; with `cache_for`, also keep its affiliate link in that
        operator's cache."""
        async with self.sessionmaker() as db:
            if cache_for is not None and affiliate_url is not None:
                fresh = {
                    "affiliate_url": affiliate_url,
                    "expires_at": datetime.now(UTC) + self.cache_lifetime,
                }
                await db.execute(
                    insert(AffiliateLinkCache)
                    .values(
                        id=uuid.uuid4(), user_id=cache_for, product_key=link.product.key, **fresh
                    )
                    .on_conflict_do_update(
                        index_elements=[AffiliateLinkCache.user_id, AffiliateLinkCache.product_key],
                        set_=fresh,
                    )
                )
            await db.execute(
                update(LinkResultRow)
                .where(LinkResultRow.id == link.id)
                .values(status=status, affiliate_url=affiliate_url, error=error)
            )
            await db.commit()

    async def cached(self, user_id: uuid.UUID, product_key: str) -> str | None:
        async with self.sessionmaker() as db:
            return await db.scalar(
                select(AffiliateLinkCache.affiliate_url).where(
                    AffiliateLinkCache.user_id == user_id,
                    AffiliateLinkCache.product_key == product_key,
                    AffiliateLinkCache.expires_at > datetime.now(UTC),
                )
            )

    async def record_cached(self, user_id: uuid.UUID, links: Sequence[_Link]) -> list[_Link]:
        """Answer from the operator's cache every link that is in it, in one go: one
        lookup for them all, and their results recorded together. Returns the links the
        cache could not answer, in their order."""
        async with self.sessionmaker() as db:
            known = {
                key: url
                for key, url in await db.execute(
                    select(AffiliateLinkCache.product_key, AffiliateLinkCache.affiliate_url).where(
                        AffiliateLinkCache.user_id == user_id,
                        AffiliateLinkCache.product_key.in_({link.product.key for link in links}),
                        AffiliateLinkCache.expires_at > datetime.now(UTC),
                    )
                )
            }
            for link in links:
                if link.product.key in known:
                    await db.execute(
                        update(LinkResultRow)
                        .where(LinkResultRow.id == link.id)
                        .values(
                            status=LinkStatus.CACHED,
                            affiliate_url=known[link.product.key],
                            error=None,
                        )
                    )
            await db.commit()
        return [link for link in links if link.product.key not in known]


class _MerchantRun:
    """One draft's links of one merchant, converted in reading order."""

    def __init__(self, converter: Converter, user_id: uuid.UUID, adapter: MerchantAdapter) -> None:
        self.converter = converter
        self.user_id = user_id
        self.adapter = adapter
        # The operator's credentials, opened for each link the cache cannot answer.
        self._credentials: tuple[Credentials, datetime] | None = None
        # Why no further link can be made (not connected, expired…), once that is known.
        self._stopped: str | None = None
        self._verified = False
        # How its links were answered, and how long it waited for its turns to ask.
        self.from_cache = 0
        self.generated = 0
        self.waited_seconds = 0.0
        # MerchantPacer.made (a count) as it was when this run looked in the operator's
        # cache for all its links: while it is unchanged, the cache has nothing the run
        # hasn't seen.
        self._cache_as_of = 0
        # The links this run had made, by product: a product linked twice is asked for
        # once.
        self._own_links: dict[str, str] = {}

    async def convert(self, links: list[_Link]) -> None:
        # Noted before looking: a link made meanwhile then shows as a change.
        self._cache_as_of = self.converter.pacer.made(self.user_id, self.adapter.id)
        unknown = await self.converter.record_cached(self.user_id, links)
        self.from_cache += len(links) - len(unknown)
        for link in unknown:
            await self._generate(link)

    async def _from_cache(self, link: _Link) -> bool:
        """Answer the link from the operator's cache, if it is there."""
        url = await self.converter.cached(self.user_id, link.product.key)
        if url is None:
            return False
        await self.converter.record(link, LinkStatus.CACHED, affiliate_url=url)
        self.from_cache += 1
        return True

    async def _generate(self, link: _Link) -> None:
        if self._stopped is None and self._credentials is None:
            await self._open_credentials()
        if self._stopped is not None or self._credentials is None:
            await self.converter.fail(link, self._stopped or UNEXPECTED_ERROR)
            return
        if (own := self._own_links.get(link.product.key)) is not None:
            await self.converter.record(link, LinkStatus.CACHED, affiliate_url=own)
            self.from_cache += 1
            return
        credentials, connected_at = self._credentials
        waiting_since = time.monotonic()
        async with self.converter.pacer.turn(self.user_id, self.adapter.id) as turn:
            # Now that the turn is ours, the cache is asked again if another draft had a
            # link made since this run looked: it may be this product's (recorded within
            # that draft's turn). Then there is no call, and the next call waits no gap
            # for this turn.
            # (The run's view of the cache is not brought up to date by this: only this
            # link is looked up, so its later links are looked up in their turns too.)
            if turn.made != self._cache_as_of and await self._from_cache(link):
                self.waited_seconds += time.monotonic() - waiting_since
                return
            await turn.wait_for_gap()
            self.waited_seconds += time.monotonic() - waiting_since
            # The credentials as they are now that the turn is ours: a call before this
            # one (another draft's, or a session check) may have refreshed them, or found
            # the connection expired.
            await self._open_credentials()
            asked_at = datetime.now(UTC)
            failure: Exception | None = None
            if self._credentials is not None:
                credentials, connected_at = self._credentials
                try:
                    url = await self.adapter.generate(
                        link.product, credentials, refresh=self._refresh_credentials
                    )
                except (ConnectionExpired, GenerationFailed) as refused:
                    failure = refused
                except Exception as unexpected:
                    logger.exception("unexpected error while converting a link")
                    failure = unexpected
                else:
                    failure = None
                    # Recorded before the turn is given up, so the next in line finds it.
                    # Only the call itself is guarded above: an error here is the
                    # database's, and the job's to retry.
                    await self.converter.record(
                        link, LinkStatus.CONVERTED, affiliate_url=url, cache_for=self.user_id
                    )
                    self.generated += 1
                    turn.link_made()
                    self._own_links[link.product.key] = url
                    if self._cache_as_of == turn.made - 1:
                        # Only this run's own link is new in the cache since it looked.
                        self._cache_as_of = turn.made
                finally:
                    # The gap to the next call counts from when this one ended.
                    turn.call_ended()
        if self._credentials is None:
            await self.converter.fail(link, self._stopped or UNEXPECTED_ERROR)
            return
        if isinstance(failure, ConnectionExpired):
            # The rest of this merchant's links fail fast: they would be refused too.
            self._stopped = CONNECTION_EXPIRED
            async with self.converter.sessionmaker() as db:
                await connections.record_expired(
                    db,
                    self.converter.jobs,
                    self.user_id,
                    self.adapter.id,
                    connected_at,
                    str(failure),
                )
            logger.info("merchant connection expired during conversion")
            await self.converter.fail(link, CONNECTION_EXPIRED)
            return
        if isinstance(failure, GenerationFailed):
            await self.converter.fail(link, failure.reason)
            return
        if failure is not None:
            await self.converter.fail(link, UNEXPECTED_ERROR)
            return
        if not self._verified:
            # Recorded at once, so an expiry found by a later link is what stays.
            self._verified = True
            async with self.converter.sessionmaker() as db:
                await connections.record_verified(
                    db,
                    self.converter.jobs,
                    self.user_id,
                    self.adapter.id,
                    connected_at,
                    asked_at=asked_at,
                )

    async def _refresh_credentials(self, change: CredentialsChange) -> None:
        """Keep what the merchant's answer changed in the credentials (the run opens them
        again for its next link)."""
        if self._credentials is None:
            return
        _, connected_at = self._credentials
        async with self.converter.sessionmaker() as db:
            await connections.refresh(
                db, self.converter.vault, self.user_id, self.adapter.id, connected_at, change
            )

    async def _open_credentials(self) -> None:
        """Open the operator's credentials as they are stored now; without them
        (`_credentials` is None), `_stopped` says why."""
        self._credentials = None
        try:
            async with self.converter.sessionmaker() as db:
                # Known to be expired: Daraz is not asked again until new credentials.
                self._credentials = await connections.credentials(
                    db, self.converter.vault, self.user_id, self.adapter.id, refuse_expired=True
                )
        except connections.NotConnected:
            self._stopped = _not_connected(self.adapter)
        except connections.KnownExpired:
            self._stopped = CONNECTION_EXPIRED
        except (VaultLocked, VaultError):
            logger.exception("merchant connection could not be opened")
            self._stopped = _unreadable(self.adapter)
