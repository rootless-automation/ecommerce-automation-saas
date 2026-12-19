"""Listener connections: an operator's own Telegram account, connected in the portal, that
the system uses to read their listened channels (ADR-0005).

Connecting takes steps over several portal requests: the phone number (Telegram sends a
code), the code, and the 2FA password if the account has one. Between steps the
half-logged-in session is kept, sealed, in a pending login. Sessions are sealed by the
vault and opened only to call Telegram; nothing here returns them.

No database transaction stays open while Telegram is called.
"""

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import ColumnElement, delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.identity import TELEGRAM
from app.jobs import Jobs
from app.listener.mtproto import Account, LoginRefused, Mtproto, PasswordNeeded, SignedIn
from app.models import ListenerConnection, ListenerLogin, LoginIdentity, User
from app.vault import Vault, VaultError

logger = logging.getLogger(__name__)


class ListenerState(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"
    NOT_CONNECTED = "not_connected"


class LoginStep(StrEnum):
    CODE = "code"
    PASSWORD = "password"


class LoginNotStarted(Exception):
    """No login is waiting for this step: never started, finished, or too old."""

    reason = "Your login has expired or wasn't started. Enter your phone number again."


class AccountTaken(Exception):
    """The Telegram account is another operator's: their listener, or their own account."""

    reason = (
        "This Telegram account belongs to another operator (as their listener or their own "
        "account). Connect a different one."
    )


class ListenerUnavailable(Exception):
    """The operator has no working listener connection."""

    reason = "Your listener connection isn't working."


class ListenerNotConnected(ListenerUnavailable):
    reason = "Connect a Telegram account first: the listener isn't connected."


# What to do once a listener connection stopped working.
RECONNECT = "Log in again to reconnect."


class ListenerExpired(ListenerUnavailable):
    reason = f"Your listener connection stopped working. {RECONNECT}"


@dataclass(frozen=True)
class ActiveSession:
    """The listener connection's session string, opened for a call to Telegram, and when
    it was connected (which identifies it: a reconnect replaces it)."""

    session: str
    connected_at: datetime


class PhoneRefused(Exception):
    reason = "Enter a phone number in the international format, like +8801XXXXXXXXX."


@dataclass(frozen=True)
class PendingLoginView:
    step: LoginStep
    phone: str
    expires_at: datetime


@dataclass(frozen=True)
class ListenerView:
    """What the operator may see of their listener connection: never its session."""

    state: ListenerState
    account: Account | None = None
    connected_at: datetime | None = None
    last_post_at: datetime | None = None
    expired_at: datetime | None = None
    last_error: str | None = None
    login: PendingLoginView | None = None


def _connection_context(user_id: uuid.UUID) -> str:
    return f"listener_connection:{user_id}"


def _login_context(user_id: uuid.UUID) -> str:
    return f"listener_login:{user_id}"


_PHONE = re.compile(r"\+?\d{7,15}")


def _normalised_phone(phone: str) -> str:
    digits = re.sub(r"[\s\-().]", "", phone)
    if not _PHONE.fullmatch(digits):
        raise PhoneRefused
    return digits if digits.startswith("+") else "+" + digits


# Rows are written with upserts (Core statements), which don't update rows this session
# already holds; and sessions don't expire them on commit. So reads always refresh.
_FRESH = {"populate_existing": True}


async def _connection(
    db: AsyncSession, user_id: uuid.UUID, *, with_session: bool = False
) -> ListenerConnection | None:
    """The operator's listener connection; with its sealed session only if asked for (to
    open it): a row read for its status carries none (app.models)."""
    found = select(ListenerConnection).where(ListenerConnection.user_id == user_id)
    if with_session:
        found = found.options(undefer(ListenerConnection.secret))
    return await db.scalar(found.execution_options(**_FRESH))


async def _pending(
    db: AsyncSession, user_id: uuid.UUID, *, with_session: bool = False
) -> ListenerLogin | None:
    """The operator's login in progress, if it hasn't run out of time; with its sealed
    session only if asked for."""
    found = select(ListenerLogin).where(ListenerLogin.user_id == user_id)
    if with_session:
        found = found.options(undefer(ListenerLogin.secret))
    login = await db.scalar(found.execution_options(**_FRESH))
    if login is None or login.expires_at <= datetime.now(UTC):
        return None
    return login


def _view(row: ListenerConnection | None, login: ListenerLogin | None) -> ListenerView:
    pending = (
        PendingLoginView(LoginStep(login.step), login.phone, login.expires_at)
        if login is not None
        else None
    )
    if row is None:
        return ListenerView(ListenerState.NOT_CONNECTED, login=pending)
    return ListenerView(
        ListenerState(row.status),
        account=Account(row.telegram_user_id, row.display_name, row.username),
        connected_at=row.connected_at,
        last_post_at=row.last_post_at,
        expired_at=row.expired_at,
        last_error=row.last_error,
        login=pending,
    )


async def view(db: AsyncSession, user_id: uuid.UUID) -> ListenerView:
    return _view(await _connection(db, user_id), await _pending(db, user_id))


async def of_every_operator(db: AsyncSession) -> list[tuple[uuid.UUID, ListenerView]]:
    """Each operator's listener connection, connected or not (logins in progress left out)."""
    users = list(await db.scalars(select(User.id).order_by(User.created_at, User.id)))
    rows = {row.user_id: row for row in await db.scalars(select(ListenerConnection))}
    return [(user_id, _view(rows.get(user_id), None)) for user_id in users]


async def start_login(
    db: AsyncSession,
    vault: Vault,
    mtproto: Mtproto,
    user_id: uuid.UUID,
    phone: str,
    *,
    lifetime: timedelta,
) -> ListenerView:
    """Ask Telegram to send a login code to the phone's account. Replaces any login in
    progress. Raises PhoneRefused, LoginRefused, TelegramUnreachable, MtprotoUnavailable."""
    phone = _normalised_phone(phone)
    await db.commit()
    sent = await mtproto.send_code(phone)
    fresh = {
        "phone": phone,
        "phone_code_hash": sent.phone_code_hash,
        "secret": vault.seal(sent.session.encode(), context=_login_context(user_id)),
        "step": LoginStep.CODE.value,
        "expires_at": datetime.now(UTC) + lifetime,
    }
    await db.execute(
        insert(ListenerLogin)
        .values(user_id=user_id, **fresh)
        .on_conflict_do_update(index_elements=[ListenerLogin.user_id], set_=fresh)
    )
    await db.commit()
    logger.info("listener login started")
    return await view(db, user_id)


async def _step(
    db: AsyncSession, vault: Vault, user_id: uuid.UUID, step: LoginStep
) -> tuple[ListenerLogin, str]:
    """The login waiting for this step, and its session opened. Raises LoginNotStarted."""
    login = await _pending(db, user_id, with_session=True)
    if login is None or login.step != step.value:
        raise LoginNotStarted
    try:
        session = vault.open(login.secret, context=_login_context(user_id)).decode()
    except VaultError as error:
        await cancel_login(db, user_id)
        raise LoginNotStarted from error
    await db.commit()
    return login, session


async def submit_code(
    db: AsyncSession, vault: Vault, mtproto: Mtproto, user_id: uuid.UUID, code: str
) -> ListenerView:
    """The code Telegram sent. Connects, or moves on to the 2FA password step. Raises
    LoginNotStarted, LoginRefused (a wrong code may be tried again), AccountTaken."""
    login, session = await _step(db, vault, user_id, LoginStep.CODE)
    try:
        result = await mtproto.sign_in_with_code(
            session, login.phone, login.phone_code_hash, code.strip()
        )
    except LoginRefused as refused:
        if refused.must_restart:
            await cancel_login(db, user_id)
        raise
    if isinstance(result, PasswordNeeded):
        login.step = LoginStep.PASSWORD.value
        login.secret = vault.seal(result.session.encode(), context=_login_context(user_id))
        await db.commit()
        return await view(db, user_id)
    return await _connect(db, vault, mtproto, user_id, result)


async def submit_password(
    db: AsyncSession, vault: Vault, mtproto: Mtproto, user_id: uuid.UUID, password: str
) -> ListenerView:
    """The account's 2FA password. Raises LoginNotStarted, LoginRefused, AccountTaken."""
    _, session = await _step(db, vault, user_id, LoginStep.PASSWORD)
    signed_in = await mtproto.sign_in_with_password(session, password)
    return await _connect(db, vault, mtproto, user_id, signed_in)


async def _connect(
    db: AsyncSession, vault: Vault, mtproto: Mtproto, user_id: uuid.UUID, signed_in: SignedIn
) -> ListenerView:
    """Store the new session as the operator's listener connection, replacing any earlier
    one. A previous session of another account is logged out."""
    account = signed_in.account
    await db.execute(delete(ListenerLogin).where(ListenerLogin.user_id == user_id))
    taken = await db.scalar(
        select(ListenerConnection.id).where(
            ListenerConnection.telegram_user_id == account.telegram_user_id,
            ListenerConnection.user_id != user_id,
        )
    )
    # Nor another operator's own account: its forwards to the bot are that operator's.
    someone_elses = await db.scalar(
        select(LoginIdentity.user_id).where(
            LoginIdentity.provider == TELEGRAM,
            LoginIdentity.provider_user_id == str(account.telegram_user_id),
            LoginIdentity.user_id != user_id,
        )
    )
    if taken is not None or someone_elses is not None:
        await db.commit()
        await _log_out_quietly(mtproto, signed_in.session)
        raise AccountTaken
    previous = await _connection(db, user_id, with_session=True)
    replaced: str | None = None
    if previous is not None and previous.telegram_user_id != account.telegram_user_id:
        replaced = _opened(vault, previous)
    fresh = {
        "secret": vault.seal(signed_in.session.encode(), context=_connection_context(user_id)),
        "telegram_user_id": account.telegram_user_id,
        "display_name": account.display_name[:255],
        "username": account.username,
        "status": ListenerState.ACTIVE.value,
        "connected_at": datetime.now(UTC),
        "last_error": None,
        # Connecting again ends an expiry, and with it its alert.
        "expired_at": None,
        "alerted_at": None,
        "last_post_at": None,
    }
    try:
        await db.execute(
            insert(ListenerConnection)
            .values(id=uuid.uuid4(), user_id=user_id, **fresh)
            .on_conflict_do_update(index_elements=[ListenerConnection.user_id], set_=fresh)
        )
        await db.commit()
    except IntegrityError as error:
        # Another operator connected the same account at the same moment.
        await db.rollback()
        await _log_out_quietly(mtproto, signed_in.session)
        raise AccountTaken from error
    logger.info("listener connected")
    if replaced is not None:
        await _log_out_quietly(mtproto, replaced)
    return await view(db, user_id)


def _is_active() -> ColumnElement[bool]:
    return ListenerConnection.status == ListenerState.ACTIVE.value


async def active_operators(db: AsyncSession) -> list[uuid.UUID]:
    """Operators whose listener connection is active."""
    return list(await db.scalars(select(ListenerConnection.user_id).where(_is_active())))


async def active_account(db: AsyncSession, user_id: uuid.UUID) -> int | None:
    """The Telegram user ID of the operator's listener account, while it is active."""
    return await db.scalar(
        select(ListenerConnection.telegram_user_id).where(
            ListenerConnection.user_id == user_id, _is_active()
        )
    )


async def owner_of_account(db: AsyncSession, telegram_user_id: int) -> uuid.UUID | None:
    """The operator this Telegram account is the active listener of, if any."""
    return await db.scalar(
        select(ListenerConnection.user_id).where(
            ListenerConnection.telegram_user_id == telegram_user_id, _is_active()
        )
    )


async def active_session(db: AsyncSession, vault: Vault, user_id: uuid.UUID) -> ActiveSession:
    """The operator's listener connection, opened for a call to Telegram. Raises
    ListenerNotConnected, or ListenerExpired when it expired or can't be opened."""
    row = await _connection(db, user_id, with_session=True)
    if row is None:
        raise ListenerNotConnected
    if row.status != ListenerState.ACTIVE.value:
        raise ListenerExpired
    session = _opened(vault, row)
    if session is None:
        raise ListenerExpired
    return ActiveSession(session, row.connected_at)


async def record_expired(
    db: AsyncSession, jobs: Jobs, user_id: uuid.UUID, connected_at: datetime, reason: str
) -> None:
    """Telegram ended the session connected at `connected_at`: the connection is expired
    until the operator logs in again, and they are alerted. Only that session's
    connection, and only once (a reconnect meanwhile is not marked with what the old
    session showed; finding it ended again doesn't alert again)."""
    expired = await db.scalar(
        update(ListenerConnection)
        .where(
            ListenerConnection.user_id == user_id,
            ListenerConnection.connected_at == connected_at,
            ListenerConnection.status == ListenerState.ACTIVE.value,
        )
        .values(status=ListenerState.EXPIRED.value, expired_at=datetime.now(UTC), last_error=reason)
        .returning(ListenerConnection.id)
    )
    await db.commit()
    if expired is None:
        return
    logger.info("listener connection expired")
    await jobs.defer_listener_expiry_alert(user_id)


async def cancel_login(db: AsyncSession, user_id: uuid.UUID) -> None:
    await db.execute(delete(ListenerLogin).where(ListenerLogin.user_id == user_id))
    await db.commit()


async def disconnect(db: AsyncSession, vault: Vault, mtproto: Mtproto, user_id: uuid.UUID) -> None:
    """Disconnect and wipe: the session is logged out on Telegram (if it can be) and
    deleted, with any login in progress."""
    row = await _connection(db, user_id, with_session=True)
    session = _opened(vault, row) if row is not None else None
    await db.execute(delete(ListenerConnection).where(ListenerConnection.user_id == user_id))
    await db.execute(delete(ListenerLogin).where(ListenerLogin.user_id == user_id))
    await db.commit()
    if session is not None:
        await _log_out_quietly(mtproto, session)
    logger.info("listener disconnected")


def _opened(vault: Vault, row: ListenerConnection) -> str | None:
    try:
        return vault.open(row.secret, context=_connection_context(row.user_id)).decode()
    except VaultError:
        logger.warning("listener session can't be opened; not logged out")
        return None


async def _log_out_quietly(mtproto: Mtproto, session: str) -> None:
    """Best effort: a session that can't be logged out now stays listed in the account's
    Telegram devices, where the operator can end it."""
    try:
        await mtproto.log_out(session)
    except Exception:
        logger.warning("listener session not logged out", exc_info=True)
