# 06 — Followed posts are checked against their source

**What to build:** On every reconnect, and on a slow timer, the listener asks each listened channel for its followed posts by message ID. A missing post is a source deletion; a newer edit time is a source edit. Both take the paths of 02–05.

**Blocked by:** 03.

**Status:** ready-for-agent

- [ ] `Client` gains a lookup of posts by ID returning, per ID, absent or the post with its edit time; batched per channel. The fake listener gains it.
- [ ] Runs after catch-up on each (re)connect, and every 30 minutes while connected (a server setting), beside the listener's regular check in `listener/runtime.py`. It must not hold up that check or the line of forwards.
- [ ] Only posts still followed are asked for: inside the window, state `waiting` or `published`, the channel's switch on.
- [ ] A change already applied from a live event is not applied twice (compare with the edit time and state on the record). An edit already waiting in the line is not asked for again.
- [ ] An album with some items missing is an item deletion, not a post deletion.
- [ ] A channel the account can no longer read is skipped, not treated as every post deleted. The same for a lookup that fails or gets no answer.
- [ ] Protected channels are checked like any other: reading is not restricted.
- [ ] Tests: deleted while disconnected → removed on reconnect; edited while disconnected → applied on reconnect; nothing changed → no Telegram calls to the bot API; live event then re-check → applied once; channel unreadable → nothing deleted; timer finds a deletion whose event never came; an edit still in the line when the timer runs → sent once.

## Comments

**2026-12-22 — Checked against the code.** Added: what is asked for, the line of forwards (an edit waiting in it must not be queued twice), a failed lookup, and protected channels. The listener's regular check (`listener_check_seconds`, 60 s) and the line's own task are from 2026-12-08, after this was written.
