"""A thin client for the Telegram Bot API methods the system uses."""

from collections.abc import Sequence
from typing import Any

import httpx

from app.telegram.media import SUPPORTED_MEDIA, Media


class TelegramError(Exception):
    """A Bot API call that failed: Telegram refused it, or it never got an answer."""

    def __init__(
        self,
        method: str,
        status_code: int | None,
        description: str,
        *,
        retry_after: float | None = None,
        outcome_unknown: bool = False,
    ) -> None:
        super().__init__(f"{method} failed ({status_code or 'network'}): {description}")
        self.method = method
        # None when the request failed at the network level.
        self.status_code = status_code
        self.description = description
        # Seconds Telegram asks to wait before trying again (429 responses).
        self.retry_after = retry_after
        # The request reached Telegram but no answer came back (a read timeout, a dropped
        # connection): it may have taken effect, so sending it again may repeat it.
        self.outcome_unknown = outcome_unknown

    @property
    def may_have_taken_effect(self) -> bool:
        """The request may have done its work even though it failed: no answer came back,
        or a server error (often from a proxy in front of Telegram, after the request
        was passed on). Sending it again may repeat it."""
        return self.outcome_unknown or (self.status_code or 0) >= 500

    @property
    def bot_lost_the_chat(self) -> bool:
        """Telegram refused because the bot was removed or blocked, or the chat is gone.
        Telegram tells these apart only in the description's wording."""
        return not self.is_transient and (
            self.status_code == 403 or "chat not found" in self.description.lower()
        )

    @property
    def bot_lacks_rights(self) -> bool:
        """Telegram refused because the bot may not post there (it is no longer an admin,
        or lost the right to post)."""
        description = self.description.lower()
        return self.status_code == 400 and any(
            words in description for words in ("not enough rights", "administrator rights")
        )

    @property
    def is_transient(self) -> bool:
        """Network errors, rate limits, and Telegram server errors may succeed on retry.
        Anything else (bad request, bot blocked or removed) will fail again."""
        return self.status_code is None or self.status_code == 429 or self.status_code >= 500


class TelegramClient:
    def __init__(self, http: httpx.AsyncClient, *, api_base: str, token: str) -> None:
        self._http = http
        self._base = f"{api_base}/bot{token}"
        # A bot token starts with the bot's own Telegram user ID.
        self.bot_id = int(token.split(":", 1)[0])

    async def send_message(
        self,
        chat_id: int,
        text: str,
        entities: list[dict[str, Any]] | None = None,
        *,
        reply_markup: dict[str, Any] | None = None,
        link_preview: bool = True,
        reply_to: int | None = None,
    ) -> dict[str, Any]:
        """`reply_to`: the message in the chat this one answers (sent as a plain message
        if that one is gone)."""
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if reply_to is not None:
            payload["reply_parameters"] = {
                "message_id": reply_to,
                "allow_sending_without_reply": True,
            }
        if entities:
            payload["entities"] = entities
        if reply_markup:
            payload["reply_markup"] = reply_markup
        if not link_preview:
            payload["link_preview_options"] = {"is_disabled": True}
        return await self._call("sendMessage", payload)

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        entities: list[dict[str, Any]] | None = None,
        *,
        reply_markup: dict[str, Any] | None = None,
        link_preview: bool = True,
    ) -> dict[str, Any]:
        """Replace a message's text. Its inline buttons are replaced by `reply_markup`
        (removed without it)."""
        payload: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "text": text}
        if entities:
            payload["entities"] = entities
        if reply_markup:
            payload["reply_markup"] = reply_markup
        if not link_preview:
            payload["link_preview_options"] = {"is_disabled": True}
        return await self._call("editMessageText", payload)

    async def edit_message_caption(
        self,
        chat_id: int,
        message_id: int,
        caption: str | None,
        caption_entities: list[dict[str, Any]] | None = None,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Replace a media message's caption, and its inline buttons as edit_message_text."""
        payload: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id}
        if caption:
            payload["caption"] = caption
        if caption_entities:
            payload["caption_entities"] = caption_entities
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return await self._call("editMessageCaption", payload)

    async def delete_message(self, chat_id: int, message_id: int) -> dict[str, Any]:
        return await self._call("deleteMessage", {"chat_id": chat_id, "message_id": message_id})

    async def answer_callback_query(
        self, callback_query_id: str, text: str | None = None
    ) -> dict[str, Any]:
        """Acknowledge a button press, with an optional short notice for the presser."""
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        return await self._call("answerCallbackQuery", payload)

    async def send_media(
        self,
        chat_id: int,
        *,
        kind: str,
        file_id: str,
        caption: str | None = None,
        caption_entities: list[dict[str, Any]] | None = None,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"chat_id": chat_id, kind: file_id}
        if caption:
            payload["caption"] = caption
        if caption_entities:
            payload["caption_entities"] = caption_entities
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return await self._call(SUPPORTED_MEDIA[kind].send_method, payload)

    async def send_media_group(
        self,
        chat_id: int,
        media: Sequence[Media],
        *,
        caption: str | None = None,
        caption_entities: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Send an album, with the caption on its first item. Returns the sent messages.
        (Telegram allows no buttons on an album.)"""
        items: list[dict[str, Any]] = [{"type": m.kind, "media": m.file_id} for m in media]
        if caption:
            items[0]["caption"] = caption
            if caption_entities:
                items[0]["caption_entities"] = caption_entities
        sent = await self._call("sendMediaGroup", {"chat_id": chat_id, "media": items})
        messages: list[dict[str, Any]] = sent["result"]
        return messages

    async def get_chat(self, chat_id: int | str) -> dict[str, Any]:
        """`chat_id` is a numeric ID or a public "@username"."""
        return await self._call("getChat", {"chat_id": chat_id})

    async def get_chat_member(self, chat_id: int, user_id: int) -> dict[str, Any]:
        return await self._call("getChatMember", {"chat_id": chat_id, "user_id": user_id})

    async def set_webhook(self, url: str, secret_token: str) -> dict[str, Any]:
        return await self._call(
            "setWebhook",
            {
                "url": url,
                "secret_token": secret_token,
                # Edits in a channel: a draft's post edited in the master channel.
                "allowed_updates": ["message", "callback_query", "edited_channel_post"],
            },
        )

    async def _call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self._http.post(f"{self._base}/{method}", json=payload)
        except httpx.TransportError as exc:
            never_sent = isinstance(
                exc, httpx.ConnectError | httpx.ConnectTimeout | httpx.PoolTimeout
            )
            raise TelegramError(method, None, repr(exc), outcome_unknown=not never_sent) from exc
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code != 200 or not body.get("ok"):
            retry_after = (body.get("parameters") or {}).get("retry_after")
            raise TelegramError(
                method,
                response.status_code,
                str(body.get("description", response.text)),
                retry_after=float(retry_after) if retry_after is not None else None,
            )
        result = body["result"]
        return result if isinstance(result, dict) else {"result": result}
