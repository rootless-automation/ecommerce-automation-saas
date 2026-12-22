# 01 — Verify the Telegram behaviours the design depends on

**What to build:** Nothing shipped: answers, against real Telegram, to the points under "To verify" in ADR-0009 and to the ones the 2026-12-22 review added, written into this ticket and into the ADR.

**Blocked by:** nothing.

**Status:** ready-for-human

- [ ] Deleting late: with the test bot as admin of a channel, delete one of its own posts at about 47 hours and one past 48 hours. Record which admin rights it had and the exact refusal, if any.
- [ ] Replacing album media: publish an album with `sendMediaGroup`, then replace one item with `editMessageMedia` using a `file_id` from a post forwarded to the bot. Also edit the caption of the first item and delete one item.
- [ ] Deletions in groups: with a listener account in a channel, a supergroup and a small basic group, delete a post in each and record whether Telethon's `MessageDeleted` carries the chat ID.
- [ ] Bot's own edits: does the bot's edit of its post in the master channel come back to the webhook as `edited_channel_post`? (Also open in master-channel ticket 07.)
- [ ] Forwarding an edited post: the listener forwards a channel post, the source edits it, the listener forwards it again. Does the bot see the same origin (chat and message ID) and the edited text and media? The same for one item of an album forwarded alone.
- [ ] Edit times: does Telethon give an edit time on `MessageEdited` and on a lookup by ID, and does it change when only the media is replaced?
- [ ] Protected channels: do `MessageEdited` and `MessageDeleted` arrive for a channel with "Restrict saving content" on, and can its posts be looked up by ID?
- [ ] Limits: do `editMessageText`, `editMessageCaption`, `editMessageMedia` and `deleteMessage` count toward the per-chat and whole-bot send limits? The spec takes a turn for each until this says otherwise.
- [ ] Repeats: the exact errors for editing a message to what it already is, and for deleting one that is gone. The apply jobs count both as done.
- [ ] Update ADR-0009's "To verify" with the answers; flag any that change a decision.

## Comments

**2026-12-22 — Checked against the code.** Five checks added (forwarding an edited post, edit times, protected channels, limits, repeats): the spec's line-of-forwards and apply rules rest on them. Tickets 02 to 08 can be built against the fakes before these are answered; ticket 09's live check cannot pass without them.
