"""Where links sit in a forwarded post: visible URLs and links behind text (Telegram
entities) and URL buttons. Works on entities, never by re-parsing the text."""

from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Self

from app.telegram.updates import ForwardedContent


class LocationKind(StrEnum):
    # A URL shown in the text (a `url` entity).
    TEXT = "text"
    # A link behind text (a `text_link` entity).
    TEXT_LINK = "text_link"
    # An @username in the text (a `mention` entity).
    MENTION = "mention"
    # A URL button.
    BUTTON = "button"


@dataclass(frozen=True)
class Location:
    """Text locations are entity offset and length (UTF-16 code units, as Telegram
    counts); buttons are row and column in the keyboard."""

    kind: LocationKind
    offset: int = 0
    length: int = 0
    row: int = 0
    column: int = 0

    def to_json(self) -> dict[str, Any]:
        if self.kind == LocationKind.BUTTON:
            return {"kind": self.kind.value, "row": self.row, "column": self.column}
        return {"kind": self.kind.value, "offset": self.offset, "length": self.length}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Self:
        return cls(
            kind=LocationKind(data["kind"]),
            offset=data.get("offset", 0),
            length=data.get("length", 0),
            row=data.get("row", 0),
            column=data.get("column", 0),
        )


@dataclass(frozen=True)
class FoundLink:
    # As it appears in the post (a mention: "@username").
    url: str
    location: Location


def utf16_slice(text: str, offset: int, length: int) -> str:
    """The part of `text` an entity covers (Telegram offsets count UTF-16 code units)."""
    units = text.encode("utf-16-le")
    return units[2 * offset : 2 * (offset + length)].decode("utf-16-le")


def find_links(content: ForwardedContent) -> list[FoundLink]:
    """Every link and mention in the post, in reading order: the text, then the buttons."""
    found: list[FoundLink] = []
    text = content.text or ""
    for e in sorted(content.entities, key=lambda e: (e["offset"], e["length"])):
        offset, length = int(e["offset"]), int(e["length"])
        match e.get("type"):
            case "url":
                kind, url = LocationKind.TEXT, utf16_slice(text, offset, length)
            case "text_link":
                kind, url = LocationKind.TEXT_LINK, str(e["url"])
            case "mention":
                kind, url = LocationKind.MENTION, utf16_slice(text, offset, length)
            case _:
                continue
        found.append(FoundLink(url, Location(kind, offset=offset, length=length)))
    for r, row in enumerate(content.buttons):
        for c, button in enumerate(row):
            found.append(FoundLink(button["url"], Location(LocationKind.BUTTON, row=r, column=c)))
    return found


_SPACE = (b" \x00", b"\t\x00")
_NEWLINE = b"\n\x00"


class _Text:
    """Text as UTF-16 code units, the units Telegram's entity offsets count."""

    def __init__(self, text: str) -> None:
        self.units = text.encode("utf-16-le")

    def __len__(self) -> int:
        return len(self.units) // 2

    def at(self, i: int) -> bytes:
        return self.units[2 * i : 2 * i + 2]

    def blank(self, start: int, end: int) -> bool:
        """Only spaces and tabs between `start` and `end`."""
        return all(self.at(i) in _SPACE for i in range(start, end))

    def line_bounds(self, start: int, end: int) -> tuple[int, int]:
        """Where the line(s) holding `start`…`end` begin and end (before the newline)."""
        while start > 0 and self.at(start - 1) != _NEWLINE:
            start -= 1
        while end < len(self) and self.at(end) != _NEWLINE:
            end += 1
        return start, end

    def delete(self, start: int, end: int) -> None:
        self.units = self.units[: 2 * start] + self.units[2 * end :]

    def __str__(self) -> str:
        return self.units.decode("utf-16-le")


@dataclass(frozen=True)
class _Deletion:
    start: int
    end: int

    def shift(self, offset: int) -> int:
        """Where a position in the text before this deletion ends up after it."""
        if offset <= self.start:
            return offset
        return self.start if offset < self.end else offset - (self.end - self.start)


def _line_to_delete(text: _Text, start: int, end: int) -> _Deletion:
    """The whole line (or lines) holding `start`…`end`, with one line break: the one after
    it, or before it for the last line."""
    line_start, line_end = text.line_bounds(start, end)
    if line_end < len(text):
        return _Deletion(line_start, line_end + 1)
    return _Deletion(max(line_start - 1, 0), line_end)


def _span_to_delete(text: _Text, start: int, end: int) -> _Deletion:
    """A removed link's text, with the spacing that would be left dangling: its whole
    line when nothing else is on it, otherwise the spaces on one side."""
    line_start, line_end = text.line_bounds(start, end)
    if text.blank(line_start, start) and text.blank(end, line_end):
        return _line_to_delete(text, start, end)
    if text.blank(end, line_end):
        while start > line_start and text.at(start - 1) in _SPACE:
            start -= 1
        return _Deletion(start, line_end)
    while end < line_end and text.at(end) in _SPACE:
        end += 1
    return _Deletion(start, end)


@dataclass(frozen=True)
class Removal:
    content: ForwardedContent
    _deletions: tuple[_Deletion, ...]
    _buttons: dict[tuple[int, int], tuple[int, int]]

    def relocate(self, location: Location) -> Location:
        """Where a link that was kept sits in the content after the removal."""
        if location.kind == LocationKind.BUTTON:
            row, column = self._buttons[(location.row, location.column)]
            return Location(LocationKind.BUTTON, row=row, column=column)
        start, end = location.offset, location.offset + location.length
        for deletion in self._deletions:
            start, end = deletion.shift(start), deletion.shift(end)
        return Location(location.kind, offset=start, length=end - start)


_LINK_ENTITIES = frozenset({"url", "text_link", "mention"})


def _lines_to_delete(
    content: ForwardedContent,
    text: _Text,
    locations: Collection[Location],
    whole_lines: Collection[Location],
) -> list[tuple[int, int]]:
    """The lines (start, end before the line break) holding a link of `whole_lines` and no
    link that stays: none but links being removed (`locations`)."""
    removed = {(loc.offset, loc.length) for loc in locations if loc.kind != LocationKind.BUTTON}
    lines = set()
    for loc in whole_lines:
        if loc.kind == LocationKind.BUTTON:
            continue
        start, end = text.line_bounds(loc.offset, loc.offset + loc.length)
        if not any(
            e.get("type") in _LINK_ENTITIES
            and start <= e["offset"] < end
            and (e["offset"], e["length"]) not in removed
            for e in content.entities
        ):
            lines.add((start, end))
    return sorted(lines)


def remove(
    content: ForwardedContent,
    locations: list[Location],
    *,
    whole_lines: Collection[Location] = (),
) -> Removal:
    """Take links out of the post. A URL or mention shown in the text is deleted with the
    spacing it leaves behind; a link behind text loses its link but keeps its text; a
    button is dropped. A link also in `whole_lines` takes its whole line with it, text
    and all, when no link that stays is on that line. The remaining entities are moved
    to match."""
    text = _Text(content.text or "")
    lines = _lines_to_delete(content, text, locations, whole_lines)
    in_a_line = {
        loc
        for loc in locations
        if loc.kind != LocationKind.BUTTON
        and any(start <= loc.offset < end for start, end in lines)
    }
    unlink = {
        (loc.offset, loc.length)
        for loc in locations
        if loc.kind == LocationKind.TEXT_LINK and loc not in in_a_line
    }
    entities = [
        e
        for e in content.entities
        if not (e.get("type") == "text_link" and (e["offset"], e["length"]) in unlink)
    ]
    deletions: list[_Deletion] = []
    # A line to delete is one span, its first link standing for it.
    spans = [(start, True) for start, _ in lines] + [
        (loc.offset, False)
        for loc in locations
        if loc.kind in (LocationKind.TEXT, LocationKind.MENTION) and loc not in in_a_line
    ]
    by_offset = {loc.offset: loc for loc in locations if loc.kind != LocationKind.BUTTON}
    # From the end backwards, so the next span's offsets are still those of the original.
    for offset, whole_line in sorted(spans, reverse=True):
        if whole_line:
            deletion = _line_to_delete(text, offset, offset)
        else:
            loc = by_offset[offset]
            deletion = _span_to_delete(text, loc.offset, loc.offset + loc.length)
        text.delete(deletion.start, deletion.end)
        deletions.append(deletion)
        moved = []
        for e in entities:
            start = deletion.shift(e["offset"])
            end = deletion.shift(e["offset"] + e["length"])
            if end > start:
                moved.append({**e, "offset": start, "length": end - start})
        entities = moved

    dropped = {(loc.row, loc.column) for loc in locations if loc.kind == LocationKind.BUTTON}
    buttons: list[list[dict[str, str]]] = []
    moved_buttons: dict[tuple[int, int], tuple[int, int]] = {}
    for r, row in enumerate(content.buttons):
        kept = [(c, b) for c, b in enumerate(row) if (r, c) not in dropped]
        if not kept:
            continue
        for new_c, (c, _) in enumerate(kept):
            moved_buttons[(r, c)] = (len(buttons), new_c)
        buttons.append([b for _, b in kept])

    new_text = str(text)
    edited = ForwardedContent(
        text=new_text if new_text or content.media else None,
        entities=entities,
        media=content.media,
        buttons=buttons,
        source_channel=content.source_channel,
    )
    return Removal(edited, tuple(deletions), moved_buttons)


def _moved(position: int, start: int, end: int, new_end: int, *, closing: bool) -> int:
    """Where a position ends up when the text from `start` to `end` is replaced by text
    ending at `new_end`. An entity edge inside the replaced span moves to its edge
    (`closing`: the entity's end)."""
    if position <= start:
        return position
    if position >= end:
        return position + new_end - end
    return new_end if closing else start


def replace_urls(content: ForwardedContent, urls: list[tuple[Location, str]]) -> ForwardedContent:
    """Put a new URL at each location: a URL shown in the text is replaced (and the
    entities moved to match), a link behind text or a URL button gets the new target.
    Nothing else in the post changes."""
    targets = {
        (loc.offset, loc.length): url for loc, url in urls if loc.kind == LocationKind.TEXT_LINK
    }
    entities = [
        {**e, "url": targets[(e["offset"], e["length"])]}
        if e.get("type") == "text_link" and (e["offset"], e["length"]) in targets
        else e
        for e in content.entities
    ]
    text = _Text(content.text or "")
    shown = sorted(
        ((loc, url) for loc, url in urls if loc.kind == LocationKind.TEXT),
        key=lambda pair: pair[0].offset,
        reverse=True,
    )
    # From the end backwards, so the next location's offsets are still the original ones.
    for loc, url in shown:
        start, end = loc.offset, loc.offset + loc.length
        replacement = url.encode("utf-16-le")
        text.units = text.units[: 2 * start] + replacement + text.units[2 * end :]
        new_end = start + len(replacement) // 2
        moved = []
        for e in entities:
            first = _moved(e["offset"], start, end, new_end, closing=False)
            last = _moved(e["offset"] + e["length"], start, end, new_end, closing=True)
            moved.append({**e, "offset": first, "length": last - first})
        entities = moved

    buttons = {(loc.row, loc.column): url for loc, url in urls if loc.kind == LocationKind.BUTTON}
    return ForwardedContent(
        text=str(text) if content.text is not None else None,
        entities=entities,
        media=content.media,
        buttons=[
            [
                {**button, "url": buttons[(r, c)]} if (r, c) in buttons else button
                for c, button in enumerate(row)
            ]
            for r, row in enumerate(content.buttons)
        ],
        source_channel=content.source_channel,
    )
