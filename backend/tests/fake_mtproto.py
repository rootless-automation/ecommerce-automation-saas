"""A fake of Telegram's user-account API behind the Mtproto seam (app.listener.mtproto).

It knows some accounts (phone, Telegram ID, name, maybe a 2FA password), issues login codes
and session strings, and records which sessions were logged out. Session strings look like
secrets, so tests can check they never leave the server.

Connected clients hear posts made with `post` in the chats their account is in, and their
forwards are recorded; `bot_updates` turns a forward into the updates the bot's webhook
receives, as Telegram would deliver them.

A chat can be protected ("Restrict saving content", ADR-0013): a forward from it is refused,
and a copy (`FakeClient.copy`) is recorded like a forward, with its marker message.
"""

import asyncio
import dataclasses
import itertools
import time
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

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
    PasswordNeeded,
    Refusal,
    SignedIn,
    TelegramUnreachable,
)


@dataclass
class FakeAccount:
    phone: str
    account: Account
    password: str | None = None
    # The chats the account is in, as Telegram lists them.
    dialogs: list[Dialog] = field(default_factory=list)


@dataclass
class FakePost:
    """A message in a channel or group, with Bot API-style entities and URL buttons."""

    message_id: int
    text: str | None = None
    entities: list[dict[str, Any]] = field(default_factory=list)
    buttons: list[list[dict[str, str]]] = field(default_factory=list)
    photo: str | None = None
    # The photo's size in bytes, as Telegram tells before anything is downloaded.
    file_size: int = 80_000
    date: int = 1764300000
    sender_id: int | None = None
    via_bot_id: int | None = None
    # A post that is itself a forward: its origin as the Bot API gives it (Telegram keeps
    # the first origin when it is forwarded again).
    forward_origin: dict[str, Any] | None = None

    def urls(self) -> list[str]:
        text = (self.text or "").encode("utf-16-le")
        found = []
        for e in self.entities:
            if e["type"] == "url":
                start, end = 2 * e["offset"], 2 * (e["offset"] + e["length"])
                found.append(text[start:end].decode("utf-16-le"))
            elif e["type"] == "text_link":
                found.append(e["url"])
        return found + [b["url"] for row in self.buttons for b in row]


@dataclass
class FakeForward:
    """A forward the listener made: posts of one chat, to `to`, as the account's messages
    `forwarded_ids` in that chat."""

    account: FakeAccount
    from_chat_id: int
    posts: list[FakePost]
    to: str | int
    forwarded_ids: list[int]
    delivered: bool = False
    at: float = field(default_factory=time.monotonic)
    # For a copy: its marker message's text and ID in the chat with `to`
    # (`forwarded_ids` are then the copy's own messages, after the marker).
    marker_text: str | None = None
    marker_id: int | None = None


@dataclass
class _Session:
    phone: str
    phone_code_hash: str
    code: str
    awaiting_password: bool = False
    signed_in: bool = False
    logged_out: bool = False


@dataclass
class FakeMtproto:
    accounts: dict[str, FakeAccount] = field(default_factory=dict)
    sessions: dict[str, _Session] = field(default_factory=dict)
    logged_out: list[str] = field(default_factory=list)
    # The next calls fail like this (once each).
    next_refusals: list[LoginRefused] = field(default_factory=list)
    unreachable: bool = False
    configured: bool = True
    # Posts by (chat ID, message ID), and the forwards and deletions clients made.
    posted: dict[tuple[int, int], FakePost] = field(default_factory=dict)
    # Each chat's posts (an album as one), by their first message ID.
    history: dict[int, dict[int, tuple[FakePost, ...]]] = field(default_factory=dict)
    # Called inside each history read: a post arriving live during catch-up.
    during_history: Any = None
    # Sessions whose client has caught up and listens.
    _ready: set[str] = field(default_factory=set)
    forwards: list[FakeForward] = field(default_factory=list)
    deleted_own: list[tuple[str | int, int]] = field(default_factory=list)
    # The next forwards fail like this (once each).
    next_forward_refusals: list[Exception] = field(default_factory=list)
    # Called inside each forward, before it returns: Telegram delivering the forward to
    # the bot before the listener has heard back.
    during_forward: Any = None
    # Chats with "Restrict saving content" on, and whether Telegram says so with each
    # post heard (it may not: the forward's refusal is then the first sign).
    protected: set[int] = field(default_factory=set)
    posts_say_protected: bool = True
    # The next copies fail like this (once each), and the files copies downloaded.
    next_copy_failures: list[Exception] = field(default_factory=list)
    downloaded: list[str] = field(default_factory=list)
    # How long a copy takes (its files downloaded and uploaded again); a forward takes none.
    copy_seconds: float = 0.0
    _listening: dict[str, Any] = field(default_factory=dict)
    # Sessions whose live client is to lose its connection.
    _dropped: set[str] = field(default_factory=set)
    # Clients (by identity) that no longer get answers from Telegram.
    _deaf: set[int] = field(default_factory=set)
    _clients: list["FakeClient"] = field(default_factory=list)
    _ids: Iterator[int] = field(default_factory=lambda: itertools.count(1))
    _update_ids: Iterator[int] = field(default_factory=lambda: itertools.count(900_000))

    def add_account(
        self,
        phone: str,
        telegram_user_id: int,
        name: str,
        *,
        username: str | None = None,
        password: str | None = None,
    ) -> Account:
        account = Account(telegram_user_id, name, username)
        self.accounts[phone] = FakeAccount(phone, account, password)
        return account

    def join(
        self,
        phone: str,
        chat_id: int,
        title: str,
        *,
        username: str | None = None,
        kind: ChatKind = ChatKind.CHANNEL,
        owner: bool = False,
    ) -> None:
        """The account joins a chat (in the Telegram app); `owner`: it created the chat."""
        self.accounts[phone].dialogs.append(
            Dialog(chat_id, title, username, kind, owner, chat_id in self.protected)
        )

    def protect(self, chat_id: int, on: bool = True) -> None:
        """The chat's owner switches "Restrict saving content" on (or off)."""
        (self.protected.add if on else self.protected.discard)(chat_id)
        for account in self.accounts.values():
            account.dialogs[:] = [
                dataclasses.replace(d, protected=on) if d.chat_id == chat_id else d
                for d in account.dialogs
            ]

    def leave(self, phone: str, chat_id: int) -> None:
        dialogs = self.accounts[phone].dialogs
        dialogs[:] = [d for d in dialogs if d.chat_id != chat_id]

    def rename(self, phone: str, chat_id: int, title: str, username: str | None = None) -> None:
        dialogs = self.accounts[phone].dialogs
        dialogs[:] = [
            dataclasses.replace(d, title=title, username=username) if d.chat_id == chat_id else d
            for d in dialogs
        ]

    async def drop_connection(self, phone: str) -> None:
        """The account's live client loses its connection to Telegram (a network drop):
        its session still works. Returns once it has stopped listening."""
        self._dropped.update(key for key in self._listening if self.sessions[key].phone == phone)
        async with asyncio.timeout(2):
            while self.listening(phone):  # noqa: ASYNC110
                await asyncio.sleep(0.01)

    def go_deaf(self, phone: str) -> None:
        """The account's live client stops getting answers from Telegram while its
        connection stays up: each request runs out of time. A fresh client works."""
        self._deaf.update(
            id(client) for client in self._clients if self.sessions[client.session].phone == phone
        )

    def deaf(self, phone: str) -> bool:
        return any(
            id(c) in self._deaf for c in self._clients if self.sessions[c.session].phone == phone
        )

    def end_sessions(self) -> None:
        """Every session stops working, as when the account logs them out in Telegram."""
        for session in self.sessions.values():
            session.logged_out = True

    def code_for(self, phone: str) -> str:
        """The latest login code sent to the phone (what the operator reads in Telegram)."""
        return [s.code for s in self.sessions.values() if s.phone == phone][-1]

    def expire_codes(self) -> None:
        for session in self.sessions.values():
            session.code = "expired"

    def signed_in_sessions(self) -> list[str]:
        return [key for key, s in self.sessions.items() if s.signed_in and not s.logged_out]

    def _new_session(self, state: _Session) -> str:
        key = f"SESSION-SECRET-{next(self._ids):04d}-c2VjcmV0"
        self.sessions[key] = state
        return key

    def _call(self) -> None:
        if not self.configured:
            raise MtprotoUnavailable
        if self.unreachable:
            raise TelegramUnreachable("connection refused")
        if self.next_refusals:
            raise self.next_refusals.pop(0)

    async def send_code(self, phone: str) -> CodeSent:
        self._call()
        if phone not in self.accounts:
            raise LoginRefused(Refusal.NO_ACCOUNT)
        n = next(self._ids)
        state = _Session(phone, phone_code_hash=f"hash-{n}", code=f"{10000 + n}")
        return CodeSent(self._new_session(state), state.phone_code_hash)

    async def sign_in_with_code(
        self, session: str, phone: str, phone_code_hash: str, code: str
    ) -> SignedIn | PasswordNeeded:
        self._call()
        state = self.sessions[session]
        assert (state.phone, state.phone_code_hash) == (phone, phone_code_hash)
        if state.code == "expired":
            raise LoginRefused(Refusal.CODE_EXPIRED)
        if code != state.code:
            raise LoginRefused(Refusal.WRONG_CODE)
        account = self.accounts[phone]
        # Telegram's session string changes as the login moves on.
        del self.sessions[session]
        if account.password is not None:
            state.awaiting_password = True
            return PasswordNeeded(self._new_session(state))
        state.signed_in = True
        return SignedIn(self._new_session(state), account.account)

    async def sign_in_with_password(self, session: str, password: str) -> SignedIn:
        self._call()
        state = self.sessions[session]
        assert state.awaiting_password
        account = self.accounts[state.phone]
        if password != account.password:
            raise LoginRefused(Refusal.WRONG_PASSWORD)
        state.awaiting_password = False
        state.signed_in = True
        return SignedIn(session, account.account)

    def _alive(self, session: str) -> _Session:
        state = self.sessions[session]
        if not state.signed_in or state.logged_out:
            raise LoginRefused(Refusal.SESSION_ENDED)
        return state

    @asynccontextmanager
    async def connect(self, session: str) -> AsyncIterator["FakeClient"]:
        self._call()
        self._alive(session)
        client = FakeClient(self, session)
        self._clients.append(client)
        try:
            yield client
        finally:
            self._clients.remove(client)
            self._deaf.discard(id(client))

    def listening(self, phone: str) -> bool:
        """A client of the account's has caught up and is listening for posts."""
        return any(self.sessions[key].phone == phone for key in self._ready)

    async def wait_listening(self, phone: str) -> None:
        """Wait until a client of the account listens (the listener starts in the
        background)."""
        async with asyncio.timeout(2):
            # Polling: the fake's state changes in plain (sync) test helpers too.
            while not self.listening(phone):  # noqa: ASYNC110
                await asyncio.sleep(0.01)

    async def post(self, chat_id: int, *posts: FakePost) -> None:
        """Someone posts in a chat: one message, or an album of several. Every listening
        client whose account is in the chat hears it, once, and finishes handling it."""
        heard = self.post_unheard(chat_id, *posts)
        for session, on_post in list(self._listening.items()):
            account = self.accounts[self.sessions[session].phone]
            if any(d.chat_id == chat_id for d in account.dialogs):
                await on_post(heard)

    def post_unheard(self, chat_id: int, *posts: FakePost) -> ChannelPost:
        """Someone posts in a chat, and no client hears it live (the listener was down or
        missed it): only reading the chat's history finds it."""
        for post in posts:
            self.posted[(chat_id, post.message_id)] = post
        self.history.setdefault(chat_id, {})[posts[0].message_id] = posts
        return self._channel_post(chat_id, posts)

    def _channel_post(self, chat_id: int, posts: tuple[FakePost, ...]) -> ChannelPost:
        return dataclasses.replace(
            _channel_post(chat_id, posts),
            protected=chat_id in self.protected if self.posts_say_protected else None,
        )

    def _kind(self, account: FakeAccount, chat_id: int) -> ChatKind:
        return next(d.kind for d in account.dialogs if d.chat_id == chat_id)

    def bot_updates(self, forward: FakeForward) -> list[dict[str, Any]]:
        """The updates the bot receives for a forward: one message per post (an album's
        parts share a media group), sent by the listener account in its chat with the
        bot, with the forward's origin as the Bot API gives it."""
        forward.delivered = True
        user_id = forward.account.account.telegram_user_id
        album = len(forward.posts) > 1
        updates = []
        origin: dict[str, Any]
        private = {
            "chat": {"id": user_id, "type": "private", "first_name": "Listener"},
            "from": {"id": user_id, "is_bot": False, "first_name": "Listener"},
        }
        marker_message: dict[str, Any] | None = None
        if forward.marker_text is not None:
            # A copy: the marker first, then the copy's messages replying to it.
            marker_message = {
                "message_id": forward.marker_id,
                "date": forward.posts[0].date + 4,
                **private,
                "text": forward.marker_text,
            }
            updates.append({"update_id": next(self._update_ids), "message": marker_message})
        for post, forwarded_id in zip(forward.posts, forward.forwarded_ids, strict=True):
            if marker_message is not None:
                origin = {}
            elif post.forward_origin is not None:
                origin = post.forward_origin
            elif self._kind(forward.account, forward.from_chat_id) is ChatKind.CHANNEL:
                dialog = next(
                    d for d in forward.account.dialogs if d.chat_id == forward.from_chat_id
                )
                chat: dict[str, Any] = {
                    "id": forward.from_chat_id,
                    "type": "channel",
                    "title": "Source",
                }
                if dialog.username:
                    # A public channel: the Bot API gives its username.
                    chat["username"] = dialog.username
                origin = {
                    "type": "channel",
                    "chat": chat,
                    "message_id": post.message_id,
                    "date": post.date,
                }
            else:
                origin = {"type": "hidden_user", "sender_user_name": "Someone", "date": post.date}
            message: dict[str, Any] = {"message_id": forwarded_id, "date": post.date + 5, **private}
            if marker_message is not None:
                message["reply_to_message"] = marker_message
            else:
                message["forward_origin"] = origin
            if post.photo is not None:
                message["photo"] = [
                    {"file_id": post.photo, "file_unique_id": post.photo, "width": 90, "height": 90}
                ]
                if post.text is not None:
                    message["caption"] = post.text
                    message["caption_entities"] = post.entities
            else:
                message["text"] = post.text
                message["entities"] = post.entities
            if post.buttons and marker_message is None:
                # A user account can't attach buttons: a copy has none of its own.
                message["reply_markup"] = {"inline_keyboard": post.buttons}
            if album:
                message["media_group_id"] = f"fwd-{forward.forwarded_ids[0]}"
            updates.append({"update_id": next(self._update_ids), "message": message})
        return updates

    def undelivered(self) -> list[FakeForward]:
        return [f for f in self.forwards if not f.delivered]

    async def log_out(self, session: str) -> None:
        self._call()
        self.sessions[session].logged_out = True
        self.logged_out.append(session)


@dataclass(eq=False)
class FakeClient:
    fake: FakeMtproto
    session: str

    @property
    def _account(self) -> FakeAccount:
        return self.fake.accounts[self.fake.sessions[self.session].phone]

    def _answered(self) -> None:
        if id(self) in self.fake._deaf:
            raise TelegramUnreachable("no answer in time")

    async def list_dialogs(self) -> list[Dialog]:
        self.fake._call()
        self.fake._alive(self.session)
        self._answered()
        return list(self._account.dialogs)

    async def check(self) -> None:
        self._answered()

    async def listen(self, on_post: Any, on_ready: Any) -> None:
        self.fake._alive(self.session)
        self.fake._listening[self.session] = on_post
        try:
            await on_ready()
            self.fake._ready.add(self.session)
            # Until the session ends (end_sessions, log_out: plain helpers, so polled), or
            # the connection drops.
            while not self.fake.sessions[self.session].logged_out:  # noqa: ASYNC110
                if self.session in self.fake._dropped:
                    self.fake._dropped.discard(self.session)
                    raise TelegramUnreachable("connection lost")
                await asyncio.sleep(0.01)
            raise LoginRefused(Refusal.SESSION_ENDED)
        finally:
            self.fake._listening.pop(self.session, None)
            self.fake._ready.discard(self.session)

    async def history(self, chat_id: int, after_id: int) -> list[ChannelPost]:
        self.fake._alive(self.session)
        if self.fake.during_history is not None:
            await self.fake.during_history()
        found = self.fake.history.get(chat_id, {})
        return [
            self.fake._channel_post(chat_id, found[first])
            for first in sorted(found)
            if first > after_id
        ]

    async def latest_message_id(self, chat_id: int) -> int | None:
        self.fake._alive(self.session)
        found = self.fake.history.get(chat_id, {})
        return max((p.message_id for posts in found.values() for p in posts), default=None)

    async def forward(
        self, from_chat_id: int, message_ids: Sequence[int], to: str | int
    ) -> list[int]:
        self.fake._alive(self.session)
        if self.fake.next_forward_refusals:
            raise self.fake.next_forward_refusals.pop(0)
        if from_chat_id in self.fake.protected:
            raise LoginRefused(Refusal.FORWARDS_RESTRICTED)
        posts = [self.fake.posted[(from_chat_id, m)] for m in message_ids]
        forwarded = [next(self.fake._ids) + 5000 for _ in posts]
        self.fake.forwards.append(FakeForward(self._account, from_chat_id, posts, to, forwarded))
        if self.fake.during_forward is not None:
            await self.fake.during_forward()
        return forwarded

    async def copy(
        self,
        from_chat_id: int,
        message_ids: Sequence[int],
        to: str | int,
        *,
        token: str,
        max_file_bytes: int,
    ) -> list[int]:
        self.fake._alive(self.session)
        if self.fake.next_forward_refusals:
            raise self.fake.next_forward_refusals.pop(0)
        if self.fake.next_copy_failures:
            raise self.fake.next_copy_failures.pop(0)
        posts = [self.fake.posted[(from_chat_id, m)] for m in message_ids]
        for post in posts:
            if post.photo is not None and post.file_size > max_file_bytes:
                raise CannotCopy(CopyProblem.TOO_LARGE, f"{post.file_size} bytes")
        self.fake.downloaded += [post.photo for post in posts if post.photo is not None]
        await asyncio.sleep(self.fake.copy_seconds)
        marker_id = next(self.fake._ids) + 5000
        copied = [next(self.fake._ids) + 5000 for _ in posts]
        buttons = [row for post in posts for row in post.buttons]
        self.fake.forwards.append(
            FakeForward(
                self._account,
                from_chat_id,
                posts,
                to,
                copied,
                marker_text=marker.compose(token, buttons),
                marker_id=marker_id,
            )
        )
        if self.fake.during_forward is not None:
            await self.fake.during_forward()
        return [marker_id, *copied]

    async def delete_own(self, chat: str | int, message_ids: Sequence[int]) -> None:
        self.fake._alive(self.session)
        self.fake.deleted_own += [(chat, m) for m in message_ids]


def _forwarded_from(posts: tuple[FakePost, ...]) -> ForwardOrigin | None:
    """What the listener reads of a post that is itself a forward (from Telegram's
    MessageFwdHeader): the channel post it came from, or only its date."""
    origins = [p.forward_origin for p in posts if p.forward_origin is not None]
    if not origins:
        return None
    if origins[0]["type"] == "channel":
        return ForwardOrigin(
            date=origins[0]["date"],
            chat_id=origins[0]["chat"]["id"],
            message_ids=tuple(o["message_id"] for o in origins),
        )
    return ForwardOrigin(date=origins[0]["date"])


def _channel_post(chat_id: int, posts: tuple[FakePost, ...]) -> ChannelPost:
    return ChannelPost(
        chat_id=chat_id,
        message_ids=tuple(p.message_id for p in posts),
        urls=tuple(url for p in posts for url in p.urls()),
        date=posts[0].date,
        sender_id=posts[0].sender_id,
        via_bot_id=posts[0].via_bot_id,
        forwarded_from=_forwarded_from(posts),
    )
