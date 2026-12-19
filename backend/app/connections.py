"""Merchant connections: an operator's access to a merchant's link generator (a logged-in
dashboard session, an API key), which the system uses to call it as them.

Credentials are sealed by the vault when saved and opened only where they are used (to
call the merchant). Nothing here returns them; callers get a ConnectionView.

The sealed secret is read from the database as seldom as can be: a Daraz session is about
19 KB, a draft's links each need it, and what the database sends counts against its plan
(docs/research/database-egress-after-the-health-check-fix.md). The process holds each
connection's secret as it last read or wrote it, still sealed, and asks the database only
for the stored secret's digest: the secret itself is read again only when another process
has changed it. A row read for its status carries no secret (app.models).
"""

import hashlib
import json
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import ColumnElement, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs import Jobs
from app.links.merchants import (
    ConnectionExpired,
    Credentials,
    CredentialsChange,
    GenerationFailed,
    MerchantAdapter,
    Refresh,
)
from app.models import AffiliateLinkCache, ConnectionExpiry, MerchantConnection, User
from app.vault import Vault

logger = logging.getLogger(__name__)


class ConnectionState(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"
    NOT_CONNECTED = "not_connected"


class NotConnected(Exception):
    """The operator has no connection to this merchant."""


class KnownExpired(Exception):
    """The connection was already found expired: it needs new credentials."""


@dataclass(frozen=True)
class ConnectionView:
    """What the operator may see of a merchant connection: never its credentials."""

    merchant: str
    state: ConnectionState
    connected_at: datetime | None = None
    last_verified_at: datetime | None = None
    last_checked_at: datetime | None = None
    expired_at: datetime | None = None
    last_error: str | None = None


@dataclass(frozen=True)
class VerifyResult:
    connection: ConnectionView
    affiliate_url: str | None
    error: str | None


def _context(user_id: uuid.UUID, merchant: str) -> str:
    """What a sealed secret is bound to: whose connection to which merchant."""
    return f"merchant_connection:{user_id}:{merchant}"


def _view(merchant: str, row: MerchantConnection | None) -> ConnectionView:
    if row is None:
        return ConnectionView(merchant, ConnectionState.NOT_CONNECTED)
    return ConnectionView(
        merchant,
        ConnectionState(row.status),
        connected_at=row.connected_at,
        last_verified_at=row.last_verified_at,
        last_checked_at=row.last_checked_at,
        expired_at=row.expired_at,
        last_error=row.last_error,
    )


async def _row(db: AsyncSession, user_id: uuid.UUID, merchant: str) -> MerchantConnection | None:
    """The connection as stored now, without its secret."""
    return await db.scalar(
        select(MerchantConnection)
        .where(MerchantConnection.user_id == user_id, MerchantConnection.merchant == merchant)
        # Even if `db` read the row before: it may have changed since.
        .execution_options(populate_existing=True)
    )


# Each connection's secret as this process last read or wrote it, still sealed (nothing
# opened is kept), by operator and merchant. It is used only after the database has said
# that the stored secret has this digest, so a copy that fell behind (another process
# refreshed the cookies, the operator pasted new ones) is never used: it is read again.
_held: dict[tuple[uuid.UUID, str], bytes] = {}


def _digest(sealed: bytes) -> str:
    """As Postgres's md5() gives it."""
    return hashlib.md5(sealed, usedforsecurity=False).hexdigest()


def _hold(user_id: uuid.UUID, merchant: str, sealed: bytes) -> None:
    _held[(user_id, merchant)] = sealed


async def view(db: AsyncSession, user_id: uuid.UUID, adapter: MerchantAdapter) -> ConnectionView:
    return _view(adapter.id, await _row(db, user_id, adapter.id))


async def of_every_operator(
    db: AsyncSession, adapters: Sequence[MerchantAdapter]
) -> list[tuple[uuid.UUID, ConnectionView]]:
    """Each operator's connection to each of these merchants, connected or not."""
    users = list(await db.scalars(select(User.id).order_by(User.created_at, User.id)))
    rows = {
        (row.user_id, row.merchant): row for row in await db.scalars(select(MerchantConnection))
    }
    return [
        (user_id, _view(adapter.id, rows.get((user_id, adapter.id))))
        for user_id in users
        for adapter in adapters
    ]


async def save(
    db: AsyncSession,
    vault: Vault,
    jobs: Jobs,
    user_id: uuid.UUID,
    adapter: MerchantAdapter,
    pasted: str,
) -> ConnectionView:
    """Connect (or reconnect) with what the operator pasted into the credential form; it
    replaces any earlier credentials. Raises CredentialsRefused, leaving them as they were."""
    # No transaction stays open while the adapter asks the merchant about them.
    await db.commit()
    credentials = await adapter.credentials_from(pasted)
    secret = vault.seal(json.dumps(credentials).encode(), context=_context(user_id, adapter.id))
    now = datetime.now(UTC)
    fresh = {
        "secret": secret,
        "status": ConnectionState.ACTIVE.value,
        "connected_at": now,
        "last_verified_at": None,
        "last_checked_at": None,
        "last_error": None,
        # New credentials end the expiry, and with it the alert sent for it.
        "expired_at": None,
        "alerted_at": None,
    }
    await db.execute(
        insert(MerchantConnection)
        .values(id=uuid.uuid4(), user_id=user_id, merchant=adapter.id, **fresh)
        .on_conflict_do_update(
            index_elements=[MerchantConnection.user_id, MerchantConnection.merchant],
            set_=fresh,
        )
    )
    await _forget_affiliate_links(db, user_id, adapter.id)
    await db.commit()
    _hold(user_id, adapter.id, secret)
    await _report_skipped(db, jobs, user_id, adapter.id)
    return await view(db, user_id, adapter)


async def credentials(
    db: AsyncSession,
    vault: Vault,
    user_id: uuid.UUID,
    merchant: str,
    *,
    refuse_expired: bool = False,
) -> tuple[Credentials, datetime]:
    """The operator's credentials for the merchant, opened for a call to it, and when they
    were saved (which identifies them). Raises NotConnected, or with `refuse_expired`,
    KnownExpired for credentials already found expired."""
    # One statement says what the connection is now and which secret is stored; the
    # secret itself comes with a second one only if this process doesn't hold it.
    row = (
        await db.execute(
            select(
                MerchantConnection.id,
                MerchantConnection.status,
                MerchantConnection.connected_at,
                func.md5(MerchantConnection.secret),
            ).where(MerchantConnection.user_id == user_id, MerchantConnection.merchant == merchant)
        )
    ).one_or_none()
    if row is None:
        raise NotConnected
    connection_id, status, connected_at, digest = row
    held = _held.get((user_id, merchant))
    if held is not None and _digest(held) == digest:
        sealed = held
    else:
        # Read with what it belongs to, in one statement: new credentials saved since
        # the statement above come with their own `connected_at`.
        row = (
            await db.execute(
                select(
                    MerchantConnection.status,
                    MerchantConnection.connected_at,
                    MerchantConnection.secret,
                ).where(MerchantConnection.id == connection_id)
            )
        ).one_or_none()
        if row is None:
            raise NotConnected
        status, connected_at, sealed = row
        _hold(user_id, merchant, sealed)
    if refuse_expired and status == ConnectionState.EXPIRED.value:
        raise KnownExpired
    opened = vault.open(sealed, context=_context(user_id, merchant))
    return json.loads(opened), connected_at


async def refresh(
    db: AsyncSession,
    vault: Vault,
    user_id: uuid.UUID,
    merchant: str,
    connected_at: datetime,
    change: CredentialsChange,
) -> Credentials | None:
    """Apply what the merchant's answer changed (a refreshed session cookie, say) to the
    credentials saved at `connected_at`, and commit; returns them as they are now. They
    stay the same connection: its status, the time it was saved and the operator's cached
    affiliate links are kept. None if new credentials were saved meanwhile (the change is
    not theirs). The row is locked while it changes, and the change is made to the secret
    stored then, so two answers at once both count. If it fails, nothing of it stays in
    `db`'s transaction."""
    try:
        row = (
            await db.execute(
                select(MerchantConnection.id, func.md5(MerchantConnection.secret))
                .where(
                    MerchantConnection.user_id == user_id,
                    MerchantConnection.merchant == merchant,
                    MerchantConnection.connected_at == connected_at,
                )
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            await db.rollback()
            return None
        connection_id, digest = row
        context = _context(user_id, merchant)
        held = _held.get((user_id, merchant))
        if held is not None and _digest(held) == digest:
            sealed = held
        else:
            # The row is locked: this is the secret the digest was of.
            read = await db.scalar(
                select(MerchantConnection.secret).where(MerchantConnection.id == connection_id)
            )
            if read is None:
                await db.rollback()
                return None
            sealed = read
        stored: Credentials = json.loads(vault.open(sealed, context=context))
        changed = change(stored)
        if changed != stored:
            sealed = vault.seal(json.dumps(changed).encode(), context=context)
            # The secret goes to the database and is not asked back.
            await db.execute(
                update(MerchantConnection)
                .where(MerchantConnection.id == connection_id)
                .values(secret=sealed)
            )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    # Held only once it is stored: the next use finds it by its digest, without a read.
    _hold(user_id, merchant, sealed)
    return changed


def refresher(
    db: AsyncSession, vault: Vault, user_id: uuid.UUID, merchant: str, connected_at: datetime
) -> Refresh:
    """What an adapter calls to keep a change to the credentials saved at `connected_at`
    (refresh)."""
    return lambda change: refresh(db, vault, user_id, merchant, connected_at, change)


async def verify(
    db: AsyncSession, vault: Vault, jobs: Jobs, user_id: uuid.UUID, adapter: MerchantAdapter
) -> VerifyResult:
    """Convert the adapter's test product with the operator's connection, and record what
    that showed: verified, expired, or another error. Raises NotConnected."""
    creds, connected_at = await credentials(db, vault, user_id, adapter.id)
    # No transaction stays open during the call to the merchant.
    await db.commit()
    affiliate_url: str | None = None
    error: str | None = None
    asked_at = datetime.now(UTC)
    try:
        affiliate_url = await adapter.generate(
            adapter.test_product,
            creds,
            refresh=refresher(db, vault, user_id, adapter.id, connected_at),
        )
        await record_verified(db, jobs, user_id, adapter.id, connected_at, asked_at=asked_at)
    except ConnectionExpired as expired:
        error = str(expired)
        await record_expired(db, jobs, user_id, adapter.id, connected_at, error)
    except GenerationFailed as failed:
        error = failed.reason
        # An expired connection keeps the reason it expired: what the alert and the
        # portal tell the operator to do.
        await _record(db, user_id, adapter.id, connected_at, _is_active(), last_error=error)
    return VerifyResult(await view(db, user_id, adapter), affiliate_url, error)


async def record_verified(
    db: AsyncSession,
    jobs: Jobs,
    user_id: uuid.UUID,
    merchant: str,
    connected_at: datetime,
    *,
    asked_at: datetime,
) -> None:
    """The merchant made a link with the credentials saved at `connected_at`, asked at
    `asked_at`. A connection found expired after that was asked stays expired: the link
    was made before the expiry, and says nothing about the connection now."""
    await _record(
        db,
        user_id,
        merchant,
        connected_at,
        or_(
            _is_active(),
            # Expired before this migration's columns existed: when is not known.
            MerchantConnection.expired_at.is_(None),
            MerchantConnection.expired_at < asked_at,
        ),
        status=ConnectionState.ACTIVE.value,
        last_verified_at=datetime.now(UTC),
        last_error=None,
        # Working again ends the expiry, and with it its alert: a later one alerts again.
        expired_at=None,
        alerted_at=None,
    )
    await _report_skipped(db, jobs, user_id, merchant)


async def skip_if_expired(db: AsyncSession, user_id: uuid.UUID, merchants: set[str]) -> bool:
    """A listened post whose merchant links are all of these merchants: skipped, and
    counted on their connections, if every one of them is expired (its links would only
    fail). Not committed: it commits with the caller's work."""
    if not merchants:
        return False
    is_expired = (
        (MerchantConnection.user_id == user_id)
        & MerchantConnection.merchant.in_(merchants)
        & (MerchantConnection.status == ConnectionState.EXPIRED.value)
    )
    expired = set(await db.scalars(select(MerchantConnection.merchant).where(is_expired)))
    if expired != merchants:
        return False
    # Still expired as it is counted: a count landing after the reset would be told
    # with the next expiry's.
    await db.execute(
        update(MerchantConnection)
        .where(is_expired)
        .values(skipped_while_expired=MerchantConnection.skipped_while_expired + 1)
    )
    return True


async def _report_skipped(db: AsyncSession, jobs: Jobs, user_id: uuid.UUID, merchant: str) -> None:
    """The connection works again: the listened posts skipped while it was expired are
    told to the operator, once, and the count starts again from 0. The count is read
    and reset in one statement (the CTE locks the row, the update returns what it held),
    so two at once report it once. The note is queued before the reset commits: if it
    can't be, the count stays for the next time."""
    before = (
        select(MerchantConnection.id, MerchantConnection.skipped_while_expired.label("skipped"))
        .where(
            MerchantConnection.user_id == user_id,
            MerchantConnection.merchant == merchant,
            _is_active(),
            MerchantConnection.skipped_while_expired > 0,
        )
        .with_for_update()
        .cte("before")
    )
    skipped = await db.scalar(
        update(MerchantConnection)
        .where(MerchantConnection.id == before.c.id)
        .values(skipped_while_expired=0)
        .returning(before.c.skipped)
    )
    if skipped:
        try:
            await jobs.defer_skipped_while_expired_note(user_id, merchant, skipped)
        except Exception:
            await db.rollback()
            logger.exception("skipped-posts note not queued; the count is kept")
            return
    await db.commit()


async def record_checked(
    db: AsyncSession, user_id: uuid.UUID, merchant: str, connected_at: datetime
) -> None:
    """The session check found the credentials saved at `connected_at` working (unless
    they were found expired meanwhile)."""
    await _record(
        db, user_id, merchant, connected_at, _is_active(), last_checked_at=datetime.now(UTC)
    )


async def record_expired(
    db: AsyncSession,
    jobs: Jobs,
    user_id: uuid.UUID,
    merchant: str,
    connected_at: datetime,
    error: str,
) -> None:
    """The merchant asked to log in again when given the credentials saved at
    `connected_at`. The first to find it marks the connection expired, records when, and
    queues the operator's alert; finding it again changes nothing."""
    now = datetime.now(UTC)
    expired = await db.scalar(
        update(MerchantConnection)
        .where(
            MerchantConnection.user_id == user_id,
            MerchantConnection.merchant == merchant,
            MerchantConnection.connected_at == connected_at,
            MerchantConnection.status == ConnectionState.ACTIVE.value,
        )
        .values(status=ConnectionState.EXPIRED.value, expired_at=now, last_error=error)
        .returning(MerchantConnection.id)
    )
    if expired is not None:
        db.add(
            ConnectionExpiry(
                user_id=user_id, merchant=merchant, connected_at=connected_at, expired_at=now
            )
        )
    await db.commit()
    if expired is not None:
        logger.info("merchant connection expired")
        try:
            await jobs.defer_expiry_alert(expired)
        except Exception:
            # Not the caller's failure: /tick queues the alert later (expiry.queue_due).
            logger.exception("expiry alert not queued; the next tick queues it")


def _is_active() -> ColumnElement[bool]:
    return MerchantConnection.status == ConnectionState.ACTIVE.value


async def _record(
    db: AsyncSession,
    user_id: uuid.UUID,
    merchant: str,
    connected_at: datetime,
    *conditions: ColumnElement[bool],
    **changes: object,
) -> None:
    """Record what a call to the merchant showed, and commit. Only if those credentials
    are still the saved ones (new cookies pasted during the call are not marked with what
    the old ones showed), and the connection meets `conditions`."""
    await db.execute(
        update(MerchantConnection)
        .where(
            MerchantConnection.user_id == user_id,
            MerchantConnection.merchant == merchant,
            MerchantConnection.connected_at == connected_at,
            *conditions,
        )
        .values(**changes)
    )
    await db.commit()


async def disconnect(db: AsyncSession, user_id: uuid.UUID, adapter: MerchantAdapter) -> None:
    """Disconnect and wipe: the credentials are deleted, and the merchant is not connected."""
    await db.execute(
        delete(MerchantConnection).where(
            MerchantConnection.user_id == user_id, MerchantConnection.merchant == adapter.id
        )
    )
    await _forget_affiliate_links(db, user_id, adapter.id)
    await db.commit()
    _held.pop((user_id, adapter.id), None)


async def _forget_affiliate_links(db: AsyncSession, user_id: uuid.UUID, merchant: str) -> None:
    """Drop the operator's cached affiliate links for the merchant: new or wiped
    credentials may be another affiliate account's, whose links the old ones are not."""
    await db.execute(
        delete(AffiliateLinkCache).where(
            AffiliateLinkCache.user_id == user_id,
            AffiliateLinkCache.product_key.startswith(f"{merchant}:", autoescape=True),
        )
    )
