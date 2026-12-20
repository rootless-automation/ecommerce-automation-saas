# 03 — Send the bot a Copy of a protected channel's post

**What to build:** For a protected channel with *Copy protected posts* on, the line sends a **Copy**: a marker message with a token and the post's URL buttons, then the post as a reply to it. The webhook matches it to its pickup and makes a draft like any forward's.

**Blocked by:** 01, 02.

**Status:** done (not checked against Telegram: ticket 05)

## Decisions

- [x] `Client.copy(from_chat_id, message_ids, to, *, token, max_file_bytes)` returns the IDs of the marker and the copy in the chat with the bot. The Telethon client reads the messages, checks sizes, downloads media into a temporary directory, sends the marker, then the text or the file(s) with the original entities, and removes the directory whatever happens. An album goes as one album. A marker whose copy failed is deleted.
- [x] What is kept of a file: photo as photo, video as video (streamable), animation, audio and document with their attributes and file name.
- [x] `app/listener/marker.py`: `compose(token, buttons)` and `parse(text)`.
- [x] The line picks forward or copy by the channel's mark at the time it sends; a forward refused as restricted on a channel with the choice on is sent as a copy at once.
- [x] Webhook: a message that is not a forward, from the operator's active listener account, replying to a marker with the token of one of the operator's pickups that still has messages unmatched, is a listened post. Its buttons are the marker's, its source channel the pickup's. Anything else that is not a forward is ignored as before.
- [x] The marker and the copy are deleted from the listener's chat with the bot once the bot has stored the post.
- [x] Catch-up uses the same line, so a missed protected post is copied.

## Tests

- [x] Text post in a protected channel with the choice on → one draft, from that listened channel with its approval mode, text and entities as posted; marker and copy deleted.
- [x] Photo post with a URL button → the draft has the photo and the button.
- [x] Album → one draft with every item, in order, one caption.
- [x] The source's own link and @mention are taken out (the source channel is known).
- [x] The operator's own account is the listener: a typed message, and a reply to something that is no marker, are ignored; a marker with an unknown token is ignored.
- [x] The same copy delivered twice → one draft.
- [x] Missed while offline → copied in catch-up.
- [x] An unprotected channel → forwarded, never copied.

## Comments

**2026-12-20 (implemented, branch `feature/protected-channels`):**

- **Seam:** `Client.copy` in `app/listener/mtproto.py`; the marker in `app/listener/marker.py`; the line's `_send` in `app/listener/pickups.py` forwards or copies by the channel's mark, and `match_copy` finds the pickup by the marker's token. The webhook (`app/telegram/webhook.py`) takes a message that is not a forward only when `match_copy` finds one.
- **A redelivered copy** matches its pickup again (the token is the authority, not a count of messages); the draft's own update check keeps it to one draft.
- **Not tested against Telegram:** `_TelethonClient.copy` (`app/listener/telethon_mtproto.py`) is exercised by no automated test: the suite uses the fake. What it does with real photos, videos, animations, documents, thumbnails and albums, and whether an album's items each carry `reply_to_message` in the bot's update, is ticket 05's live check.
- **Not covered by a test:** an @mention of the source channel (its link is), and a listener that is the operator's own account (the test uses a separate listener account).
- Tests: `tests/test_protected_channels.py` (21). Full suite 815 passed; mypy and ruff clean; the portal builds.
