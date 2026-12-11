"""Reading forwarded posts out of Telegram updates."""

from dataclasses import dataclass, field
from typing import Any, Self

from app.telegram.media import Media, find_media

_CAPTION_SEPARATOR = "\n\n"


def _utf16_length(text: str) -> int:
    """Telegram measures entity offsets in UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


@dataclass(frozen=True)
class IncomingMessage:
    update_id: int
    sender_id: int
    chat_id: int
    message: dict[str, Any]


@dataclass(frozen=True)
class SourceChannel:
    """The channel or group a forwarded post came from, as far as Telegram tells: a
    public one has a username; a private one only its chat ID. `message_id`: the post's
    own ID there, when Telegram tells (a channel's post; an album's first item)."""

    chat_id: int | None
    username: str | None
    message_id: int | None = None

    def to_json(self) -> dict[str, Any]:
        return {"chat_id": self.chat_id, "username": self.username, "message_id": self.message_id}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Self:
        return cls(
            chat_id=data.get("chat_id"),
            username=data.get("username"),
            message_id=data.get("message_id"),
        )

    @property
    def post_link(self) -> str | None:
        """The post's public link, for a public channel's post."""
        if self.username is None or self.message_id is None:
            return None
        return f"https://t.me/{self.username}/{self.message_id}"


def source_channel(message: dict[str, Any]) -> SourceChannel | None:
    """Where a forwarded message came from, when it came from a channel or group (not
    from a person)."""
    origin = message.get("forward_origin") or {}
    chat = (
        origin.get("chat")
        if origin.get("type") == "channel"
        else origin.get("sender_chat")
        if origin.get("type") == "chat"
        else message.get("forward_from_chat")  # Bot API before 7.0
    )
    if not isinstance(chat, dict) or ("id" not in chat and not chat.get("username")):
        return None
    message_id = origin.get("message_id") or message.get("forward_from_message_id")
    return SourceChannel(
        chat_id=int(chat["id"]) if "id" in chat else None,
        username=chat.get("username"),
        message_id=int(message_id) if message_id is not None else None,
    )


@dataclass(frozen=True)
class ForwardedContent:
    """What a forwarded post carries: text (the caption, when there is media), its
    Telegram entities, the media the bot can republish by `file_id` (several for an
    album, in order), its URL buttons (rows of {"text", "url"}), and the source channel
    it was forwarded from (not published; links back to it are removed)."""

    text: str | None
    entities: list[dict[str, Any]] = field(default_factory=list)
    media: tuple[Media, ...] = ()
    buttons: list[list[dict[str, str]]] = field(default_factory=list)
    source_channel: SourceChannel | None = None

    @classmethod
    def album(cls, parts: list[tuple[int, Self]]) -> Self:
        """One post from an album's parts, given with their message IDs (in any order):
        the media in message order, and one caption on the first item, as Telegram shows
        an album. Parts usually have one caption between them; several are joined."""
        ordered = [content for _, content in sorted(parts, key=lambda part: part[0])]
        text, entities = "", []
        for content in ordered:
            if not content.text:
                continue
            if text:
                text += _CAPTION_SEPARATOR
            shift = _utf16_length(text)
            entities += [{**e, "offset": e["offset"] + shift} for e in content.entities]
            text += content.text
        return cls(
            text=text or None,
            entities=entities,
            media=tuple(m for c in ordered for m in c.media),
            source_channel=next((c.source_channel for c in ordered if c.source_channel), None),
        )

    @property
    def reply_markup(self) -> dict[str, Any] | None:
        return {"inline_keyboard": self.buttons} if self.buttons else None

    def to_json(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "entities": self.entities,
            "media": [{"type": m.kind, "file_id": m.file_id} for m in self.media],
            "buttons": self.buttons,
            "source_channel": self.source_channel and self.source_channel.to_json(),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Self:
        # Drafts stored before the rename (ADR-0006) have it as "master_channel".
        origin = data.get("source_channel") or data.get("master_channel")
        return cls(
            text=data.get("text"),
            entities=data.get("entities") or [],
            media=tuple(Media(kind=m["type"], file_id=m["file_id"]) for m in data["media"]),
            buttons=data.get("buttons") or [],
            source_channel=SourceChannel.from_json(origin) if origin else None,
        )


@dataclass(frozen=True)
class ButtonPress:
    """An inline button pressed under one of the bot's messages."""

    callback_query_id: str
    presser_id: int
    data: str
    # The message the button is under (absent when Telegram no longer has it).
    chat_id: int | None = None
    message_id: int | None = None


def button_press(update: dict[str, Any]) -> ButtonPress | None:
    query = update.get("callback_query")
    if not isinstance(query, dict) or "id" not in query or "id" not in (query.get("from") or {}):
        return None
    message = query.get("message") or {}
    chat = message.get("chat") or {}
    return ButtonPress(
        callback_query_id=str(query["id"]),
        presser_id=int(query["from"]["id"]),
        data=str(query.get("data") or ""),
        chat_id=int(chat["id"]) if "id" in chat else None,
        message_id=int(message["message_id"]) if "message_id" in message else None,
    )


@dataclass(frozen=True)
class EditedPost:
    """A post in a channel as it is after someone edited it. Telegram doesn't say who."""

    chat_id: int
    message_id: int
    message: dict[str, Any]


def edited_channel_post(update: dict[str, Any]) -> EditedPost | None:
    message = update.get("edited_channel_post")
    if not isinstance(message, dict):
        return None
    chat = message.get("chat") or {}
    if "id" not in chat or "message_id" not in message:
        return None
    return EditedPost(int(chat["id"]), int(message["message_id"]), message)


def private_message(update: dict[str, Any]) -> IncomingMessage | None:
    """The private-chat message carried by an update, if any."""
    message = update.get("message")
    if not isinstance(message, dict):
        return None
    sender = message.get("from") or {}
    chat = message.get("chat") or {}
    if chat.get("type") != "private" or "id" not in sender:
        return None
    return IncomingMessage(
        update_id=int(update["update_id"]),
        sender_id=int(sender["id"]),
        chat_id=int(chat["id"]),
        message=message,
    )


def is_forward(message: dict[str, Any]) -> bool:
    return "forward_origin" in message or "forward_date" in message


def forwarded_content(message: dict[str, Any]) -> ForwardedContent | None:
    """The content of a forwarded post, or None when it has nothing the system supports."""
    buttons = url_buttons(message)
    origin = source_channel(message)
    media = find_media(message)
    if media is not None:
        return ForwardedContent(
            text=message.get("caption"),
            entities=message.get("caption_entities", []),
            media=(media,),
            buttons=buttons,
            source_channel=origin,
        )
    if message.get("text"):
        return ForwardedContent(
            text=message["text"],
            entities=message.get("entities", []),
            buttons=buttons,
            source_channel=origin,
        )
    return None


def media_group_id(message: dict[str, Any]) -> str | None:
    """Set when the message is one part of an album."""
    group = message.get("media_group_id")
    return str(group) if group is not None else None


def url_buttons(message: dict[str, Any]) -> list[list[dict[str, str]]]:
    """The message's URL buttons, row by row. Other kinds (callback buttons of the bot
    that made the post, and so on) would do nothing once this bot republishes them."""
    rows = (message.get("reply_markup") or {}).get("inline_keyboard") or []
    kept = [
        [{"text": str(b["text"]), "url": str(b["url"])} for b in row if "url" in b and "text" in b]
        for row in rows
    ]
    return [row for row in kept if row]
