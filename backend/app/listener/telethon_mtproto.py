"""Mtproto (app.listener.mtproto) through Telethon. The only module that imports it."""

import asyncio
import contextlib
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from typing import Any

from telethon import TelegramClient, errors, events, functions, utils
from telethon.sessions import StringSession
from telethon.tl.types import (
    InputMediaUploadedDocument,
    InputMediaUploadedPhoto,
    MessageEntityTextUrl,
    MessageEntityUrl,
    MessageMediaWebPage,
    PeerChannel,
)

from app.listener import marker
from app.listener.mtproto import (
    Account,
    CannotCopy,
    ChannelPost,
    ChatKind,
    CodeSent,
    CopyProblem,
    Dialog,
    ForwardOrigin,
    LoginRefused,
    MtprotoUnavailable,
    OnPost,
    PasswordNeeded,
    Refusal,
    SignedIn,
    TelegramUnreachable,
)

# Catch-up reads at most this many (the newest) missed messages per chat.
_HISTORY_LIMIT = 1000


@contextmanager
def _translated() -> Iterator[None]:
    """Telethon's errors as the seam's."""
    try:
        yield
    except errors.FloodWaitError as error:
        raise LoginRefused(Refusal.FLOOD_WAIT, wait_seconds=error.seconds) from error
    except errors.RPCError as error:
        raise _refusal(error) from error
    except (OSError, TimeoutError, ConnectionError) as error:
        raise TelegramUnreachable(str(error) or "no answer in time") from error


@asynccontextmanager
async def _answered(within_seconds: float) -> AsyncIterator[None]:
    """Telethon's errors as the seam's, and no answer in time as TelegramUnreachable.
    Telethon's own timeout covers connecting only: a request on a connection that is up
    but no longer hears Telegram (its replies dropped after the clock jumped, say) would
    wait forever."""
    with _translated():
        async with asyncio.timeout(within_seconds):
            yield


class TelethonMtproto:
    def __init__(
        self,
        api_id: int | None,
        api_hash: str,
        *,
        timeout_seconds: float,
        copy_timeout_seconds: float = 300.0,
    ) -> None:
        self._api_id = api_id
        self._api_hash = api_hash
        self._timeout = timeout_seconds
        self._copy_timeout = copy_timeout_seconds

    def _new(self, session: str, *, receive_updates: bool) -> Any:
        if not self._api_id or not self._api_hash:
            raise MtprotoUnavailable
        return TelegramClient(
            StringSession(session),
            self._api_id,
            self._api_hash,
            receive_updates=receive_updates,
            # A FloodWait is the caller's to wait out (or give up), not Telethon's.
            flood_sleep_threshold=0,
            timeout=self._timeout,
        )

    @asynccontextmanager
    async def _client(self, session: str) -> AsyncIterator[Any]:
        """A client for a few requests (logging in, out), within a time limit."""
        client = self._new(session, receive_updates=False)
        try:
            with _translated():
                async with asyncio.timeout(self._timeout * 2):
                    await client.connect()
                    yield client
        finally:
            await client.disconnect()

    @asynccontextmanager
    async def connect(self, session: str) -> AsyncIterator["_TelethonClient"]:
        client = self._new(session, receive_updates=True)
        try:
            with _translated():
                async with asyncio.timeout(self._timeout * 2):
                    await client.connect()
                    if not await client.is_user_authorized():
                        raise LoginRefused(Refusal.SESSION_ENDED)
                    # Fills Telethon's cache of chats, so numeric chat IDs resolve.
                    await client.get_dialogs()
            yield _TelethonClient(client, self._timeout, self._copy_timeout)
        finally:
            await client.disconnect()

    async def send_code(self, phone: str) -> CodeSent:
        async with self._client("") as client:
            sent = await client.send_code_request(phone)
            return CodeSent(client.session.save(), sent.phone_code_hash)

    async def sign_in_with_code(
        self, session: str, phone: str, phone_code_hash: str, code: str
    ) -> SignedIn | PasswordNeeded:
        async with self._client(session) as client:
            try:
                user = await client.sign_in(phone, code, phone_code_hash=phone_code_hash)
            except errors.SessionPasswordNeededError:
                return PasswordNeeded(client.session.save())
            return SignedIn(client.session.save(), _account(user))

    async def sign_in_with_password(self, session: str, password: str) -> SignedIn:
        async with self._client(session) as client:
            user = await client.sign_in(password=password)
            return SignedIn(client.session.save(), _account(user))

    async def log_out(self, session: str) -> None:
        async with self._client(session) as client:
            await client.log_out()


class _TelethonClient:
    def __init__(self, client: Any, timeout_seconds: float, copy_timeout_seconds: float) -> None:
        self._client = client
        self._timeout = timeout_seconds
        self._copy_timeout = copy_timeout_seconds

    async def list_dialogs(self) -> list[Dialog]:
        async with _answered(self._timeout * 2):
            return [_dialog(dialog) async for dialog in self._client.iter_dialogs()]

    async def check(self) -> None:
        async with _answered(self._timeout):
            await self._client(functions.updates.GetStateRequest())

    async def listen(self, on_post: OnPost, on_ready: Callable[[], Awaitable[None]]) -> None:
        async def single(event: Any) -> None:
            if event.message.grouped_id is None:  # an album's parts come as one Album event
                await on_post(_post([event.message]))

        async def album(event: Any) -> None:
            await on_post(_post(list(event.messages)))

        def in_a_channel_or_group(event: Any) -> bool:
            return not event.is_private

        handlers = [
            (single, events.NewMessage(func=in_a_channel_or_group)),
            (album, events.Album(func=in_a_channel_or_group)),
        ]
        for handler, event in handlers:
            self._client.add_event_handler(handler, event)
        try:
            # Telethon runs the handlers by itself meanwhile: live posts keep coming.
            await on_ready()
            with _translated():
                await self._client.run_until_disconnected()
        finally:
            for handler, event in handlers:
                self._client.remove_event_handler(handler, event)

    async def history(self, chat_id: int, after_id: int) -> list[ChannelPost]:
        # Up to ten pages of a hundred messages.
        async with _answered(self._timeout * 4):
            # The newest missed messages matter most: read newest first, then in order.
            messages = [
                m
                async for m in self._client.iter_messages(
                    chat_id, min_id=after_id, limit=_HISTORY_LIMIT
                )
            ]
        messages.reverse()
        posts: list[ChannelPost] = []
        album: list[Any] = []
        for message in messages:
            if album and message.grouped_id != album[0].grouped_id:
                posts.append(_post(album))
                album = []
            if message.grouped_id is None:
                posts.append(_post([message]))
            else:
                album.append(message)
        if album:
            posts.append(_post(album))
        return posts

    async def latest_message_id(self, chat_id: int) -> int | None:
        async with _answered(self._timeout):
            latest = await self._client.get_messages(chat_id, limit=1)
        return latest[0].id if latest else None

    async def forward(
        self, from_chat_id: int, message_ids: Sequence[int], to: str | int
    ) -> list[int]:
        async with _answered(self._timeout):
            sent = await self._client.forward_messages(
                to, list(message_ids), from_peer=from_chat_id
            )
        return [m.id for m in (sent if isinstance(sent, list) else [sent]) if m is not None]

    async def copy(
        self,
        from_chat_id: int,
        message_ids: Sequence[int],
        to: str | int,
        *,
        token: str,
        max_file_bytes: int,
    ) -> list[int]:
        sent: list[int] = []
        try:
            with _translated(), tempfile.TemporaryDirectory(prefix="copy-") as folder:
                async with asyncio.timeout(self._copy_timeout):
                    found = await self._client.get_messages(from_chat_id, ids=list(message_ids))
                    messages = [m for m in found if m is not None]
                    if not messages:
                        return []
                    for message in messages:
                        size = _file_size(message)
                        if size is not None and size > max_file_bytes:
                            raise CannotCopy(CopyProblem.TOO_LARGE, f"{size} bytes")
                    mark = await self._client.send_message(
                        to,
                        marker.compose(token, _url_buttons(messages)),
                        # As written: Telethon would read the JSON as Markdown.
                        parse_mode=None,
                        link_preview=False,
                    )
                    sent.append(mark.id)
                    sent += await self._send_copy(messages, to, mark.id, folder)
                    return sent
        except BaseException as error:
            # Nothing of a copy that failed stays in the chat: a marker alone, or the
            # copy too when only its answer was lost, would never be deleted.
            if sent:
                with contextlib.suppress(Exception):
                    async with asyncio.timeout(self._timeout):
                        await self._client.delete_messages(to, sent, revoke=False)
            cause = error.__cause__
            if isinstance(error, TelegramUnreachable) and isinstance(cause, TimeoutError):
                raise CannotCopy(CopyProblem.NO_ANSWER, "no answer in time") from error
            if isinstance(cause, errors.MediaCaptionTooLongError | errors.MessageTooLongError):
                raise CannotCopy(CopyProblem.TOO_LONG, str(error)) from error
            raise

    async def _send_copy(
        self, messages: list[Any], to: str | int, reply_to: int, folder: str
    ) -> list[int]:
        """Send the messages' text and media again, as replies to the marker: an album as
        one album. Files are downloaded into `folder` and uploaded from there. The text
        goes with the post's own entities and is never parsed (Telethon would read it as
        Markdown)."""
        with_file = [m for m in messages if _has_file(m)]
        if not with_file:
            first = messages[0]
            if not first.message:
                raise CannotCopy(CopyProblem.REFUSED, "nothing in the post can be copied")
            copied = await self._client.send_message(
                to,
                first.message,
                formatting_entities=first.entities or [],
                parse_mode=None,
                reply_to=reply_to,
                link_preview=isinstance(first.media, MessageMediaWebPage),
            )
            return [copied.id]
        media = [await self._uploaded(message, folder) for message in with_file]
        if len(media) == 1:
            copied = await self._client.send_file(
                to,
                media[0],
                caption=with_file[0].message or "",
                formatting_entities=with_file[0].entities or [],
                parse_mode=None,
                reply_to=reply_to,
            )
            return [copied.id]
        copies = await self._client.send_file(
            to,
            media,
            caption=[m.message or "" for m in with_file],
            formatting_entities=[m.entities or [] for m in with_file],
            parse_mode=None,
            reply_to=reply_to,
        )
        return [m.id for m in copies if m is not None]

    async def _uploaded(self, message: Any, folder: str) -> Any:
        """A message's file, downloaded and uploaded again, as what Telegram takes to send
        it: a photo as a photo, anything else as the document it was (a video stays a
        video, with its size and length; a file keeps its name), with its thumbnail."""
        path = await self._client.download_media(message, file=folder + "/")
        if path is None:
            raise CannotCopy(CopyProblem.REFUSED, "a file of the post can't be downloaded")
        uploaded = await self._client.upload_file(path)
        if message.photo is not None:
            return InputMediaUploadedPhoto(file=uploaded)
        document = message.document
        thumb = None
        if document.thumbs:
            thumb_path = await self._client.download_media(message, file=folder + "/", thumb=-1)
            if thumb_path is not None:
                thumb = await self._client.upload_file(thumb_path)
        return InputMediaUploadedDocument(
            file=uploaded,
            mime_type=document.mime_type,
            attributes=list(document.attributes),
            thumb=thumb,
        )

    async def delete_own(self, chat: str | int, message_ids: Sequence[int]) -> None:
        async with _answered(self._timeout):
            await self._client.delete_messages(chat, list(message_ids), revoke=False)


def _has_file(message: Any) -> bool:
    """A photo or a document (video, animation, audio, file): what is downloaded. A link
    preview is not one."""
    if isinstance(message.media, MessageMediaWebPage):
        return False
    return message.photo is not None or message.document is not None


def _file_size(message: Any) -> int | None:
    if not _has_file(message) or message.file is None:
        return None
    size = message.file.size
    return int(size) if size is not None else None


def _url_buttons(messages: list[Any]) -> marker.Buttons:
    """The post's URL buttons, row by row (other kinds do nothing once republished)."""
    rows: marker.Buttons = []
    for message in messages:
        for row in message.buttons or []:
            kept = [
                {"text": button.text, "url": button.url}
                for button in row
                if getattr(button, "url", None)
            ]
            if kept:
                rows.append(kept)
    return rows


def _post(messages: list[Any]) -> ChannelPost:
    """A post as the seam has it: its links from visible URLs, links behind text and URL
    buttons, as the merchant adapters recognise them."""
    urls: list[str] = []
    for message in messages:
        for entity, text in message.get_entities_text():
            if isinstance(entity, MessageEntityUrl):
                urls.append(text)
            elif isinstance(entity, MessageEntityTextUrl):
                urls.append(entity.url)
        for row in message.buttons or []:
            urls += [button.url for button in row if getattr(button, "url", None)]
    first = messages[0]
    return ChannelPost(
        chat_id=first.chat_id,
        message_ids=tuple(m.id for m in messages),
        urls=tuple(urls),
        date=int(first.date.timestamp()),
        sender_id=first.sender_id,
        via_bot_id=first.via_bot_id,
        forwarded_from=_forwarded_from(messages),
        protected=_chat_protected(first),
    )


def _chat_protected(message: Any) -> bool | None:
    """Whether the message's chat has "Restrict saving content" on, when Telegram sent the
    chat along with the message (it does with live posts; history may not)."""
    chat = getattr(message, "chat", None)
    if chat is None or not hasattr(chat, "noforwards"):
        return None
    return bool(chat.noforwards)


def _forwarded_from(messages: list[Any]) -> ForwardOrigin | None:
    """A forwarded post's origin from its MessageFwdHeader: a channel post (from_id a
    channel, with channel_post), as the Bot API's "channel" origin; otherwise its date."""
    headers = [m.fwd_from for m in messages if m.fwd_from is not None]
    if not headers:
        return None
    first = headers[0]
    date = int(first.date.timestamp())
    if isinstance(first.from_id, PeerChannel) and first.channel_post is not None:
        return ForwardOrigin(
            date,
            utils.get_peer_id(first.from_id),
            tuple(h.channel_post for h in headers if h.channel_post is not None),
        )
    return ForwardOrigin(date)


def _account(user: Any) -> Account:
    name = " ".join(part for part in (user.first_name, user.last_name) if part)
    return Account(user.id, name or str(user.id), user.username)


def _dialog(dialog: Any) -> Dialog:
    # A supergroup is both a channel and a group to Telethon: a group here.
    if dialog.is_group:
        kind = ChatKind.GROUP
    elif dialog.is_channel:
        kind = ChatKind.CHANNEL
    else:
        kind = ChatKind.PRIVATE
    # Telethon's dialog ID is the "marked" peer ID: the Bot API's chat ID.
    return Dialog(
        dialog.id,
        dialog.name or str(dialog.id),
        getattr(dialog.entity, "username", None),
        kind,
        is_owner=bool(getattr(dialog.entity, "creator", False)),
        protected=bool(getattr(dialog.entity, "noforwards", False)),
    )


def _refusal(error: Exception) -> LoginRefused:
    match error:
        case (
            errors.AuthKeyUnregisteredError()
            | errors.SessionRevokedError()
            | errors.SessionExpiredError()
            | errors.UserDeactivatedError()
            | errors.UserDeactivatedBanError()
            | errors.AuthKeyDuplicatedError()
        ):
            return LoginRefused(Refusal.SESSION_ENDED)
        case errors.PhoneNumberInvalidError():
            return LoginRefused(Refusal.PHONE_INVALID)
        case errors.PhoneNumberBannedError():
            return LoginRefused(Refusal.PHONE_BANNED)
        case errors.PhoneNumberUnoccupiedError():
            return LoginRefused(Refusal.NO_ACCOUNT)
        case errors.PhoneCodeInvalidError() | errors.PhoneCodeEmptyError():
            return LoginRefused(Refusal.WRONG_CODE)
        case errors.PhoneCodeExpiredError():
            return LoginRefused(Refusal.CODE_EXPIRED)
        case errors.PasswordHashInvalidError():
            return LoginRefused(Refusal.WRONG_PASSWORD)
        case errors.ChatForwardsRestrictedError():
            return LoginRefused(Refusal.FORWARDS_RESTRICTED)
        case errors.PhoneNumberFloodError():
            return LoginRefused(Refusal.FLOOD_WAIT, wait_seconds=24 * 60 * 60)
        case _:
            return LoginRefused(Refusal.OTHER, detail=getattr(error, "message", str(error)))
