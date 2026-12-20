# 03 — Send the bot a Copy of a protected channel's post

**What to build:** For a protected channel with *Copy protected posts* on, the line sends a **Copy**: a marker message with a token and the post's URL buttons, then the post as a reply to it. The webhook matches it to its pickup and makes a draft like any forward's.

**Blocked by:** 01, 02.

**Status:** ready-for-agent

## Decisions

- [ ] `Client.copy(from_chat_id, message_ids, to, *, token, max_file_bytes)` returns the IDs of the marker and the copy in the chat with the bot. The Telethon client reads the messages, checks sizes, downloads media into a temporary directory, sends the marker, then the text or the file(s) with the original entities, and removes the directory whatever happens. An album goes as one album. A marker whose copy failed is deleted.
- [ ] What is kept of a file: photo as photo, video as video (streamable), animation, audio and document with their attributes and file name.
- [ ] `app/listener/marker.py`: `compose(token, buttons)` and `parse(text)`.
- [ ] The line picks forward or copy by the channel's mark at the time it sends; a forward refused as restricted on a channel with the choice on is sent as a copy at once.
- [ ] Webhook: a message that is not a forward, from the operator's active listener account, replying to a marker with the token of one of the operator's pickups that still has messages unmatched, is a listened post. Its buttons are the marker's, its source channel the pickup's. Anything else that is not a forward is ignored as before.
- [ ] The marker and the copy are deleted from the listener's chat with the bot once the bot has stored the post.
- [ ] Catch-up uses the same line, so a missed protected post is copied.

## Tests

- [ ] Text post in a protected channel with the choice on → one draft, from that listened channel with its approval mode, text and entities as posted; marker and copy deleted.
- [ ] Photo post with a URL button → the draft has the photo and the button.
- [ ] Album → one draft with every item, in order, one caption.
- [ ] The source's own link and @mention are taken out (the source channel is known).
- [ ] The operator's own account is the listener: a typed message, and a reply to something that is no marker, are ignored; a marker with an unknown token is ignored.
- [ ] The same copy delivered twice → one draft.
- [ ] Missed while offline → copied in catch-up.
- [ ] An unprotected channel → forwarded, never copied.
