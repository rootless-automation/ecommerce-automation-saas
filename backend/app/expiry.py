"""Merchant connection expiry: the periodic session check, and the single alert in the
operator chat once a connection is found expired (by that check, a conversion, or Test
connection). New credentials end the expiry, and the next one alerts again."""

import logging
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import procrastinate
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import connections, identity
from app.connections import ConnectionState
from app.jobs import Jobs, tasks
from app.links.conversion import MerchantPacer
from app.links.merchants import (
    ConnectionExpired,
    SessionCheckFailed,
    adapter_for,
    merchant_name,
)
from app.log import log_context
from app.models import MerchantConnection
from app.telegram import tasks as telegram_tasks
from app.telegram.client import TelegramClient
from app.vault import Vault, VaultError, VaultLocked

logger = logging.getLogger(__name__)


def alert_text(name: str, reason: str | None) -> str:
    """The expiry alert: what stopped working, then the merchant's own message, which
    says what to do (log in again and paste fresh cookies)."""
    lines = [
        f"⚠ Your {name} connection has expired, so {name} links can't be converted into "
        "your affiliate links."
    ]
    if reason:
        lines.append(reason)
    return "\n".join(lines)


# When a connection's session check last got no answer (time.monotonic()), by connection:
# it is still due, and is asked again only after a pause (`queue_due`). Kept in the
# process, which is the only one that checks (docs/deployment-production.md, "One
# instance only"); after a restart the next tick simply checks again.
_unanswered: dict[uuid.UUID, float] = {}


async def queue_due(
    sessionmaker: async_sessionmaker[AsyncSession],
    jobs: Jobs,
    *,
    check_due_after: timedelta,
    retry_after: timedelta,
) -> None:
    """Queue what /tick runs: a session check for each active connection without proof
    that it works for `check_due_after` (saved, checked, or a link made with it), and any
    expiry alert not sent yet (its job gave up, or was never queued). A check that got no
    answer is not queued again for `retry_after`."""
    cutoff = datetime.now(UTC) - check_due_after
    asked_since = time.monotonic() - retry_after.total_seconds()
    for connection_id, asked_at in list(_unanswered.items()):
        if asked_at <= asked_since:
            del _unanswered[connection_id]
    async with sessionmaker() as db:
        due = list(
            await db.scalars(
                select(MerchantConnection.id).where(
                    MerchantConnection.status == ConnectionState.ACTIVE.value,
                    # GREATEST ignores NULLs: the latest of whichever are known.
                    func.greatest(
                        MerchantConnection.connected_at,
                        MerchantConnection.last_checked_at,
                        MerchantConnection.last_verified_at,
                    )
                    <= cutoff,
                )
            )
        )
        unalerted = list(
            await db.scalars(
                select(MerchantConnection.id).where(
                    MerchantConnection.status == ConnectionState.EXPIRED.value,
                    MerchantConnection.alerted_at.is_(None),
                )
            )
        )
    waiting = [connection_id for connection_id in due if connection_id in _unanswered]
    due = [connection_id for connection_id in due if connection_id not in _unanswered]
    for connection_id in due:
        await jobs.defer_check_connection(connection_id)
    if waiting:
        logger.info("%d session checks wait after getting no answer", len(waiting))
    for connection_id in unalerted:
        await jobs.defer_expiry_alert(connection_id)
    logger.info("tick queued %d session checks and %d alerts", len(due), len(unalerted))


# Not retried: whatever goes wrong, a later tick checks again (`queue_due`).
@tasks.task(name="check_connection", pass_context=True)
async def check_connection_job(context: procrastinate.JobContext, connection_id: str) -> None:
    """Check that an active merchant connection's session still works; an expired one is
    marked expired and alerted."""
    dependencies = context.additional_context
    sessionmaker: async_sessionmaker[AsyncSession] = dependencies["sessionmaker"]
    vault: Vault = dependencies["vault"]
    jobs: Jobs = dependencies["jobs"]
    pacer: MerchantPacer = dependencies["merchant_pacer"]
    merchant_http: httpx.AsyncClient = dependencies["merchant_http"]
    async with sessionmaker() as db:
        row = await db.get(MerchantConnection, uuid.UUID(connection_id))
        if row is None or row.status != ConnectionState.ACTIVE.value:
            return
        user_id, merchant = row.user_id, row.merchant
        adapter = adapter_for(merchant, merchant_http)
        if adapter is None:
            return
        with log_context(operator_id=user_id, merchant=merchant):
            try:
                async with pacer.turn(user_id, merchant):
                    # Opened within the turn: a call before this one may have refreshed
                    # them, or found the connection expired.
                    try:
                        credentials, connected_at = await connections.credentials(
                            db, vault, user_id, merchant, refuse_expired=True
                        )
                    except (connections.NotConnected, connections.KnownExpired):
                        return
                    except (VaultLocked, VaultError):
                        logger.exception("merchant connection could not be opened for its check")
                        _unanswered[row.id] = time.monotonic()
                        return
                    # No transaction stays open during the call to the merchant.
                    await db.commit()
                    await adapter.check_session(
                        credentials,
                        refresh=connections.refresher(db, vault, user_id, merchant, connected_at),
                    )
            except ConnectionExpired as expired:
                _unanswered.pop(row.id, None)
                logger.info("session check found the connection expired")
                await connections.record_expired(
                    db, jobs, user_id, merchant, connected_at, str(expired)
                )
                return
            except SessionCheckFailed as failed:
                logger.warning("session check got no answer: %s", failed.reason)
                _unanswered[row.id] = time.monotonic()
                return
            except Exception:
                logger.exception("unexpected error in the session check")
                _unanswered[row.id] = time.monotonic()
                return
            _unanswered.pop(row.id, None)
            await connections.record_checked(db, user_id, merchant, connected_at)
            logger.info("session check found the connection working")


# Retries follow the jobs' shared policy (app.jobs.TransientErrorRetry); once they give
# up, the next tick queues the alert again.
@tasks.task(name="expiry_alert", pass_context=True)
async def expiry_alert_job(context: procrastinate.JobContext, connection_id: str) -> None:
    """Tell the operator, in the operator chat, that their merchant connection expired:
    once per expiry. Sent, then recorded: a crash between the two sends it again."""
    dependencies = context.additional_context
    sessionmaker: async_sessionmaker[AsyncSession] = dependencies["sessionmaker"]
    telegram: TelegramClient = dependencies["telegram"]
    async with sessionmaker() as db:
        # Locked: two alert jobs for one expiry (a tick's and a conversion's) send once.
        row = await db.get(MerchantConnection, uuid.UUID(connection_id), with_for_update=True)
        if row is None or row.status != ConnectionState.EXPIRED.value or row.alerted_at:
            return
        with log_context(operator_id=row.user_id, merchant=row.merchant):
            # An operator's chat with the bot has their Telegram user ID as its chat ID.
            chat_id = await identity.telegram_user_id_of(db, row.user_id)
            if chat_id is None:
                logger.warning("expiry alert not sent: the operator has no Telegram account")
            else:
                name = merchant_name(row.merchant)
                # A permanent refusal (the operator blocked the bot) would refuse again.
                with telegram_tasks.permanent_errors_ignored("expiry alert not sent"):
                    await telegram.send_message(
                        chat_id, alert_text(name, row.last_error), link_preview=False
                    )
                    logger.info("expiry alert sent")
            row.alerted_at = datetime.now(UTC)
            await db.commit()


def skipped_text(name: str, skipped: int) -> str:
    posts = "post" if skipped == 1 else "posts"
    return (
        f"Skipped {skipped} {name} {posts} from listened channels while your {name} "
        "connection was expired."
    )


@tasks.task(name="skipped_while_expired_note", pass_context=True)
async def skipped_while_expired_note_job(
    context: procrastinate.JobContext, user_id: str, merchant: str, skipped: int
) -> None:
    """Tell the operator, in the operator chat, how many listened posts were skipped while
    their merchant connection was expired (sprint 2 ticket 07)."""
    dependencies = context.additional_context
    sessionmaker: async_sessionmaker[AsyncSession] = dependencies["sessionmaker"]
    telegram: TelegramClient = dependencies["telegram"]
    async with sessionmaker() as db:
        chat_id = await identity.telegram_user_id_of(db, uuid.UUID(user_id))
    if chat_id is None:
        return
    with (
        log_context(operator_id=user_id, merchant=merchant),
        telegram_tasks.permanent_errors_ignored("skipped-posts note not sent"),
    ):
        await telegram.send_message(chat_id, skipped_text(merchant_name(merchant), skipped))
