"""The marker message a Copy replies to (ADR-0013).

A post of a Protected channel reaches the bot as new messages from the listener account,
with no forward origin to match it to its pickup by, and without its URL buttons (a user
account can't attach any). So the listener first sends a marker, a short text message
holding the pickup's token and the post's buttons, and sends the copy as a reply to it:
the bot's update for each of the copy's messages then carries the marker.
"""

import json
from dataclasses import dataclass, field
from typing import Any

_PREFIX = "#pickup "

Buttons = list[list[dict[str, str]]]


@dataclass(frozen=True)
class Marker:
    token: str
    # The post's URL buttons, rows of {"text", "url"}.
    buttons: Buttons = field(default_factory=list)


def compose(token: str, buttons: Buttons) -> str:
    """The marker's text."""
    return _PREFIX + json.dumps(
        {"token": token, "buttons": buttons}, ensure_ascii=False, separators=(",", ":")
    )


def parse(text: Any) -> Marker | None:
    """The marker a message's text is, or None: anything else an account may have written
    to the bot."""
    if not isinstance(text, str) or not text.startswith(_PREFIX):
        return None
    try:
        data = json.loads(text[len(_PREFIX) :])
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("token"), str) or not data["token"]:
        return None
    return Marker(data["token"], _buttons(data.get("buttons")))


def _buttons(rows: Any) -> Buttons:
    """Only what is a row of URL buttons: the text is the account's, not the system's."""
    if not isinstance(rows, list):
        return []
    kept = [
        [
            {"text": button["text"], "url": button["url"]}
            for button in row
            if isinstance(button, dict)
            and isinstance(button.get("text"), str)
            and isinstance(button.get("url"), str)
        ]
        for row in rows
        if isinstance(row, list)
    ]
    return [row for row in kept if row]


def of_reply(message: dict[str, Any]) -> Marker | None:
    """The marker a message the bot received replies to, if it replies to one."""
    replied_to = message.get("reply_to_message")
    if not isinstance(replied_to, dict):
        return None
    return parse(replied_to.get("text"))
