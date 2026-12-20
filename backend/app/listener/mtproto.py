"""The seam between the listener and Telegram's user-account API (MTProto).

Everything the system does as an operator's Telegram account goes through `Mtproto`. The
real implementation (app.listener.telethon_mtproto) wraps Telethon; tests use a fake
(tests/fake_mtproto.py). A session is the Telethon session string: whoever holds it holds
the account, so callers seal it with the vault and never show it.

Each call opens a client for one session and closes it again, so web requests stay
stateless: logging in takes several requests, and the half-logged-in session travels
between them as a string.
"""

from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


@dataclass(frozen=True)
class Account:
    """The Telegram account a session is logged in as."""

    telegram_user_id: int
    display_name: str
    username: str | None


class ChatKind(StrEnum):
    CHANNEL = "channel"
    # Basic groups and supergroups.
    GROUP = "group"
    # Private chats with people and bots.
    PRIVATE = "private"


@dataclass(frozen=True)
class Dialog:
    """A chat the account is in. `chat_id` is in the Bot API's form (-100… for channels
    and supergroups), so it compares with destination channels' chat IDs. `is_owner`: the
    account created the chat (being an admin there isn't owning it). `protected`: its
    owner has "Restrict saving content" on, so its posts can't be forwarded (ADR-0013)."""

    chat_id: int
    title: str
    username: str | None
    kind: ChatKind
    is_owner: bool = False
    protected: bool = False


@dataclass(frozen=True)
class ForwardOrigin:
    """Where a post that is itself a forward came from. Forwarded again, it keeps this
    origin, so it is what the bot sees: a channel post (`chat_id` in the Bot API's form,
    and the origin's message ID for each of the post's messages), or only a date (a
    person, a hidden user, a group's anonymous admin)."""

    date: int
    chat_id: int | None = None
    message_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class ChannelPost:
    """A new post in a chat the account is in: one message, or every message of an album.
    `urls`: every link in it (visible URLs, links behind text, URL buttons)."""

    chat_id: int
    message_ids: tuple[int, ...]
    urls: tuple[str, ...]
    # When it was posted (Unix seconds): what the bot sees as the forward's origin date.
    date: int
    # Who posted it, when Telegram says (in groups), and the bot it was sent through.
    sender_id: int | None = None
    via_bot_id: int | None = None
    # A post that is itself a forward (a repost of another channel, say): where it came
    # from. The bot then sees that origin, not this chat.
    forwarded_from: ForwardOrigin | None = None
    # Whether the chat is protected ("Restrict saving content"), when Telegram said so
    # with the post; None when it didn't.
    protected: bool | None = None


OnPost = Callable[[ChannelPost], Awaitable[None]]


@dataclass(frozen=True)
class CodeSent:
    """Telegram sent a login code. `session` must be used for the next step."""

    session: str
    phone_code_hash: str


@dataclass(frozen=True)
class SignedIn:
    session: str
    account: Account


@dataclass(frozen=True)
class PasswordNeeded:
    """The code was right, and the account has a 2FA password. `session` must be used
    for the password step."""

    session: str


class Refusal(StrEnum):
    PHONE_INVALID = "phone_invalid"
    PHONE_BANNED = "phone_banned"
    NO_ACCOUNT = "no_account"
    WRONG_CODE = "wrong_code"
    CODE_EXPIRED = "code_expired"
    WRONG_PASSWORD = "wrong_password"
    FLOOD_WAIT = "flood_wait"
    # The session no longer works: logged out from another device, revoked, or the
    # account deactivated or banned.
    SESSION_ENDED = "session_ended"
    # A forward from a protected chat ("Restrict saving content").
    FORWARDS_RESTRICTED = "forwards_restricted"
    OTHER = "other"


_REASONS = {
    Refusal.PHONE_INVALID: (
        "Telegram doesn't accept that phone number. Use the international format, "
        "like +8801XXXXXXXXX."
    ),
    Refusal.PHONE_BANNED: "Telegram has banned this phone number.",
    Refusal.NO_ACCOUNT: "No Telegram account uses this phone number.",
    Refusal.WRONG_CODE: "That code is wrong. Enter the latest code Telegram sent you.",
    Refusal.CODE_EXPIRED: "That code has expired. Enter your phone number again for a new one.",
    Refusal.WRONG_PASSWORD: "That 2FA password is wrong.",
    Refusal.SESSION_ENDED: (
        "Telegram ended this account's session (logged out from another device, revoked, "
        "or the account limited or banned)."
    ),
    Refusal.FORWARDS_RESTRICTED: (
        "Telegram doesn't allow forwarding from this chat: its owner has restricted saving content."
    ),
}


class LoginRefused(Exception):
    """Telegram refused a login step, or a call with a session that no longer works
    (SESSION_ENDED). `reason` is written for the operator."""

    def __init__(self, refusal: Refusal, *, wait_seconds: int = 0, detail: str = "") -> None:
        self.refusal = refusal
        if refusal is Refusal.FLOOD_WAIT:
            reason = f"Telegram asks to wait {wait_seconds} s before trying again."
        elif refusal is Refusal.OTHER:
            reason = f"Telegram refused: {detail or 'unknown error'}."
        else:
            reason = _REASONS[refusal]
        super().__init__(reason)
        self.reason = reason
        self.wait_seconds = wait_seconds

    @property
    def must_restart(self) -> bool:
        """The login can't go on: it has to start again from the phone number."""
        return self.refusal is Refusal.CODE_EXPIRED


class TelegramUnreachable(Exception):
    """Telegram could not be reached (network, timeout). Trying again may work."""


class CopyProblem(StrEnum):
    # A file is over the size the caller allows (found before anything is downloaded).
    TOO_LARGE = "too_large"
    # Telegram refuses the text or caption: longer than the account may send.
    TOO_LONG = "too_long"
    # No answer in time, while downloading or sending. Trying again may work.
    NO_ANSWER = "no_answer"
    # Any other refusal by Telegram.
    REFUSED = "refused"


class CannotCopy(Exception):
    """A post could not be sent as a copy (`Client.copy`). Nothing of it is left in the
    chat it was to go to."""

    def __init__(self, problem: CopyProblem, detail: str = "") -> None:
        super().__init__(detail or problem.value)
        self.problem = problem
        self.detail = detail


class MtprotoUnavailable(Exception):
    """The server has no Telegram application ID and hash, so it can't log in as anyone."""


class Client(Protocol):
    """A connected client, logged in as one account. Telegram allows one live client per
    session, so everything done as a connected account goes through one of these. Every
    request has a time limit: without an answer in time it raises TelegramUnreachable."""

    async def list_dialogs(self) -> list[Dialog]:
        """Every chat the account is in."""
        ...

    async def check(self) -> None:
        """Make one cheap request. Raises TelegramUnreachable when Telegram doesn't answer
        in time: the connection may look up and still hear nothing."""
        ...

    async def listen(self, on_post: OnPost, on_ready: Callable[[], Awaitable[None]]) -> None:
        """Call `on_post` for each new post in the account's channels and groups (not its
        private chats), until the connection ends (it then returns) or this is cancelled.
        `on_ready` runs once posts are being heard, before waiting on them: catching up
        then misses nothing in between."""
        ...

    async def history(self, chat_id: int, after_id: int) -> list[ChannelPost]:
        """The chat's posts after message `after_id`, oldest first, an album as one post
        (at most the newest 1,000 messages)."""
        ...

    async def latest_message_id(self, chat_id: int) -> int | None:
        """The chat's latest message ID; None if it has none."""
        ...

    async def forward(
        self, from_chat_id: int, message_ids: Sequence[int], to: str | int
    ) -> list[int]:
        """Forward messages (an album as one grouped forward) to `to`, a username or user
        ID. Returns the forwarded messages' IDs in the chat with `to`."""
        ...

    async def copy(
        self,
        from_chat_id: int,
        message_ids: Sequence[int],
        to: str | int,
        *,
        token: str,
        max_file_bytes: int,
    ) -> list[int]:
        """Send `to` a copy of a post that can't be forwarded (ADR-0013): first a marker
        message (app.listener.marker) holding `token` and the post's URL buttons, then
        the post's text and media as new messages replying to it (an album as one album).
        Media goes through temporary files, gone when this returns or raises. Returns the
        IDs of the marker and the copy in the chat with `to`; nothing when the post is
        gone. Raises CannotCopy (NO_ANSWER when no answer came in time: it has a
        longer limit than other requests), and LoginRefused for a FloodWait or an ended
        session."""
        ...

    async def delete_own(self, chat: str | int, message_ids: Sequence[int]) -> None:
        """Delete messages from the account's own side of a private chat only."""
        ...


class Mtproto(Protocol):
    async def send_code(self, phone: str) -> CodeSent:
        """Ask Telegram to send a login code to the account with this phone number."""
        ...

    async def sign_in_with_code(
        self, session: str, phone: str, phone_code_hash: str, code: str
    ) -> SignedIn | PasswordNeeded: ...

    async def sign_in_with_password(self, session: str, password: str) -> SignedIn: ...

    def connect(self, session: str) -> AbstractAsyncContextManager[Client]:
        """A connected client for the session. Raises LoginRefused (SESSION_ENDED) when the
        session no longer works."""
        ...

    async def log_out(self, session: str) -> None:
        """End the session on Telegram, so the string no longer works anywhere."""
        ...
