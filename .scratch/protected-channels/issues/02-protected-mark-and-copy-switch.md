# 02 — The Protected mark, the Copy protected posts switch, and stopping when a channel becomes protected

**What to build:** The portal marks a **Protected channel** and offers *Copy protected posts* for it. A protected channel without that choice is not picked up, and the operator is told once when a listened channel becomes one. The system owner can switch copying off.

**Blocked by:** 01.

**Status:** done

## Decisions

- [x] `Dialog.protected` and `ChannelPost.protected` (None when Telegram didn't say) from the chat's `noforwards` flag. The stored mark follows them: when the account's chats are listed, and with each post heard in a listened channel.
- [x] A forward refused with `CHAT_FORWARDS_RESTRICTED` (`Refusal.FORWARDS_RESTRICTED`) marks the channel protected.
- [x] A protected channel whose `copy_protected` is off, or while the server setting is off, is not picked up: its posts count as heard and seen, no pickup is recorded.
- [x] The first time a listening channel is found protected without the choice, one alert in the operator chat names the channel and says how to pick it up again. Once per time it becomes protected.
- [x] A channel that stops being protected is forwarded from again; `copy_protected` is kept.
- [x] Portal API: a channel has `protected` and `copy_protected`; `PUT /api/listener/channels/{chat_id}` takes `copy_protected`; the list says whether copying is available (`copy_available`). Switching it on for a channel that isn't protected, or while copying is unavailable, is refused with a reason.
- [x] Portal: a *Protected* badge; under a protected channel the switch with its warning (the owner restricted copying; use a spare account), or a line saying copying is not available.
- [x] Server setting `LISTENER_COPY_PROTECTED`, default true.

## Tests

- [x] A protected chat is listed with `protected: true`; the mark is stored when the operator sets something on it.
- [x] Listening on, protected, choice off: a post with a merchant link is neither forwarded nor copied; last seen moves on.
- [x] A listened channel turns protection on: the next post is not sent, one alert; a second post, no second alert.
- [x] Its forward is refused as restricted while the mark is still off: the mark is set, the pickup leaves the line, one alert.
- [x] Protection off again: the next post is forwarded.
- [x] `copy_protected` on an unprotected channel → refused; with the server setting off → refused, and `copy_available` is false.
