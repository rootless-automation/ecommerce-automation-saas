"""Listened channels: which of the chats the operator's listener account is in get
listened to, and with which approval mode.

The account's chats are read live from Telegram each time; only chats the operator has set
something on are stored (a personal account's other chats are none of the system's
business). The operator's own destination channels and master channel are never offered,
so that the bot's own posts can't come back in.
"""

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.listener.mtproto import ChatKind, Dialog
from app.models import Channel, ListenedChannel, MasterChannel
from app.publishing_settings import ApprovalMode

if TYPE_CHECKING:
    from app.listener.runtime import Listener


class ChannelNotFound(Exception):
    reason = "The listener account isn't in that chat."


class NotJoined(Exception):
    reason = (
        "The listener account is not in this channel any more. Join it in Telegram, then "
        "switch listening on."
    )


class IsDestination(Exception):
    reason = (
        "This is one of your destination channels: listening to it would republish your own posts."
    )


class IsMasterChannel(Exception):
    reason = "This is your master channel: listening to it would pick up the bot's own posts."


class NotProtected(Exception):
    reason = "This channel is not protected: its posts are forwarded, and there is nothing to copy."


class CopyUnavailable(Exception):
    reason = "Copying posts of protected channels is not available on this system."


class ChatRole(StrEnum):
    OWNER = "owner"
    GUEST = "guest"


@dataclass(frozen=True)
class ListenedChannelView:
    chat_id: int
    title: str
    username: str | None
    kind: ChatKind
    # Whether the listener account is in the chat now.
    joined: bool
    # OWNER: the account created the chat; GUEST: any other member, admins included.
    # None when it isn't in the chat: Telegram doesn't say what it was.
    role: ChatRole | None
    listening: bool
    approval_mode: ApprovalMode
    # A Protected channel (ADR-0013): its posts can't be forwarded, and are picked up only
    # while `copy_protected`, the operator's choice for it, is on.
    protected: bool = False
    copy_protected: bool = False


@dataclass(frozen=True)
class _AccountChats:
    """The channels and groups the listener account is in, without the operator's
    destination channels and master channel, and those channels' chat IDs."""

    chats: dict[int, Dialog]
    destinations: set[int]
    master: int | None


async def _account_chats(
    db: AsyncSession, listener: "Listener", user_id: uuid.UUID
) -> _AccountChats:
    """Read the listener account's chats from Telegram (through its live client while it
    listens). Raises ListenerUnavailable, LoginRefused (SESSION_ENDED: the connection is
    then marked expired), TelegramUnreachable, MtprotoUnavailable."""
    destinations = set(await db.scalars(select(Channel.chat_id).where(Channel.user_id == user_id)))
    master = await db.scalar(select(MasterChannel.chat_id).where(MasterChannel.user_id == user_id))
    await db.commit()
    async with listener.client(user_id) as client:
        dialogs = await client.list_dialogs()
    chats = {
        dialog.chat_id: dialog
        for dialog in dialogs
        if dialog.kind is not ChatKind.PRIVATE
        and dialog.chat_id not in destinations
        and dialog.chat_id != master
    }
    return _AccountChats(chats, destinations, master)


async def _stored(db: AsyncSession, user_id: uuid.UUID) -> dict[int, ListenedChannel]:
    rows = await db.scalars(
        select(ListenedChannel)
        .where(ListenedChannel.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    return {row.chat_id: row for row in rows}


def _as_listed(dialog: Dialog) -> dict[str, Any]:
    """What is stored of a chat as Telegram lists it."""
    return {"title": dialog.title[:255], "username": dialog.username, "kind": dialog.kind.value}


def _refresh_from(row: ListenedChannel, dialog: Dialog) -> None:
    """Keep the stored title, username and kind as Telegram lists them now."""
    for name, value in _as_listed(dialog).items():
        setattr(row, name, value)


def _role(dialog: Dialog | None) -> ChatRole | None:
    if dialog is None:
        return None
    return ChatRole.OWNER if dialog.is_owner else ChatRole.GUEST


def _view(chat_id: int, dialog: Dialog | None, row: ListenedChannel | None) -> ListenedChannelView:
    if dialog is not None:
        title, username, kind = dialog.title[:255], dialog.username, dialog.kind
    else:
        assert row is not None
        title, username, kind = row.title, row.username, ChatKind(row.kind)
    return ListenedChannelView(
        chat_id,
        title,
        username,
        kind,
        joined=dialog is not None,
        role=_role(dialog),
        listening=row.listening if row is not None else False,
        approval_mode=ApprovalMode(row.approval_mode) if row is not None else ApprovalMode.MANUAL,
        protected=dialog.protected if dialog is not None else row is not None and row.protected,
        copy_protected=row.copy_protected if row is not None else False,
    )


async def list_channels(
    db: AsyncSession, listener: "Listener", user_id: uuid.UUID
) -> list[ListenedChannelView]:
    """The account's channels and groups with their settings, and stored ones the account
    has left (listed as not joined, and no longer listened to). Listened ones first, then
    by title."""
    account = await _account_chats(db, listener, user_id)
    stored = await _stored(db, user_id)
    became_protected: list[uuid.UUID] = []
    for chat_id, row in stored.items():
        if chat_id in account.chats:
            _refresh_from(row, account.chats[chat_id])
            if listener.record_protected(row, account.chats[chat_id].protected):
                became_protected.append(row.id)
        else:
            # Left: rejoining takes switching it on again.
            row.listening = False
    await db.commit()
    for channel_id in became_protected:
        await listener.alert_protected(user_id, channel_id)
    views = [
        _view(chat_id, dialog, stored.get(chat_id)) for chat_id, dialog in account.chats.items()
    ]
    views += [
        _view(chat_id, None, row)
        for chat_id, row in stored.items()
        if chat_id not in account.chats
        and chat_id not in account.destinations
        and chat_id != account.master
    ]
    return sorted(views, key=lambda v: (not v.listening, v.title.casefold(), v.chat_id))


async def update_channel(
    db: AsyncSession,
    listener: "Listener",
    user_id: uuid.UUID,
    chat_id: int,
    *,
    listening: bool | None = None,
    approval_mode: ApprovalMode | None = None,
    copy_protected: bool | None = None,
) -> ListenedChannelView:
    """Switch listening on or off, set the approval mode, or switch *Copy protected posts*
    on or off. Raises IsDestination, IsMasterChannel, ChannelNotFound, NotJoined
    (switching on a chat the account has left), NotProtected and CopyUnavailable
    (switching copying on where there is nothing to copy, or while the system owner has
    it off), and what reading the account's chats raises."""
    account = await _account_chats(db, listener, user_id)
    if chat_id in account.destinations:
        raise IsDestination
    if chat_id == account.master:
        raise IsMasterChannel
    dialog = account.chats.get(chat_id)
    row = (await _stored(db, user_id)).get(chat_id)
    if dialog is None and row is None:
        raise ChannelNotFound
    if dialog is None and listening:
        raise NotJoined
    if copy_protected:
        if not listener.copy_available:
            raise CopyUnavailable
        if not (dialog.protected if dialog is not None else row is not None and row.protected):
            raise NotProtected
    # Switched on (for the first time, or again): listening starts from the chat's latest
    # message, with no backlog from before to catch up.
    start_from: int | None = None
    became_protected = False
    if listening and (row is None or not row.listening):
        await db.commit()
        async with listener.client(user_id) as client:
            start_from = await client.latest_message_id(chat_id) or 0
    if row is None:
        assert dialog is not None
        # Two changes to a new chat at once both get here: one row, both changes on it.
        await db.execute(
            insert(ListenedChannel)
            .values(id=uuid.uuid4(), user_id=user_id, chat_id=chat_id, **_as_listed(dialog))
            .on_conflict_do_nothing(
                index_elements=[ListenedChannel.user_id, ListenedChannel.chat_id]
            )
        )
        row = await db.scalar(
            select(ListenedChannel)
            .where(ListenedChannel.user_id == user_id, ListenedChannel.chat_id == chat_id)
            .with_for_update()
        )
        assert row is not None
    if dialog is not None:
        _refresh_from(row, dialog)
        # Before the changes: switching listening on for a protected channel is the
        # operator's own doing, not something to alert them of.
        became_protected = listener.record_protected(row, dialog.protected)
    if start_from is not None and not row.listening:
        row.last_seen_message_id = start_from
    if listening is not None:
        row.listening = listening
    if approval_mode is not None:
        row.approval_mode = approval_mode.value
    if copy_protected is not None:
        row.copy_protected = copy_protected
    channel_id = row.id
    await db.commit()
    if became_protected and row.listening and not row.copy_protected:
        await listener.alert_protected(user_id, channel_id)
    await listener.refresh_channels(user_id)
    return _view(chat_id, dialog, row)
