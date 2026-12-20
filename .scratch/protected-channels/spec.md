# Spec: Protected channels — listen to channels with "Restrict saving content"

Status: ready-for-agent

Decisions: ADR-0013 (`docs/adr/0013-protected-channels-are-copied-with-consent.md`), from the grilling session of 2026-12-20 (questions 1 to 13). Terms: **Protected channel** and **Copy** in `CONTEXT.md`.

## Problem Statement

A source channel with Telegram's "Restrict saving content" can't be forwarded from. The listener's forward is refused (`CHAT_FORWARDS_RESTRICTED`), the post is dropped with a WARNING, and the portal shows nothing: listening looks switched on and nothing arrives (`docs/research/posts-not-reaching-master-channel.md`, cause 3). The operator wants these channels listened to.

## Solution

For a **Protected channel** whose *Copy protected posts* switch is on, the **Listener connection** sends the bot a **Copy** of each post in place of a forward: it reads the post, downloads its media to a temporary file, and sends a new message with the same text, media and URL buttons into its chat with the bot, as a reply to a marker message that holds a token. The webhook matches the token to the pickup and treats the message as a **Forwarded post**. Nothing after the webhook changes.

## User Stories

1. As an operator, I want to see which of my channels are protected, so that I know why one brings nothing.
2. As an operator, I want to switch on *Copy protected posts* for one channel, so that its deals reach my master channel like any other channel's.
3. As an operator, I want a channel that turns protection on to stop being picked up and to be told once, so that nothing is copied that I didn't agree to.
4. As an operator, I want a copied post to keep its text, formatting, photos, videos, album and link buttons, so that my readers see the post its source made.
5. As an operator, I want a note in my master channel when a protected post is skipped, saying from where and why, so that no post is lost silently.
6. As the system owner, I want one setting that stops all copying, so that I can react to Telegram within minutes.

## Implementation Decisions

- **Seam:** `Client.copy` beside `Client.forward` in `app/listener/mtproto.py`. The line (`ForwardLine` in `app/listener/pickups.py`) sends each pickup to the bot by one or the other, by the channel's `protected` mark. Follow-the-source sends edits the same way.
- **Knowing a channel is protected:** the chat's `noforwards` flag, read when the account's chats are listed (portal) and with each post heard; and a forward refused with `CHAT_FORWARDS_RESTRICTED` marks the channel protected.
- **Consent:** `listened_channels.copy_protected`, off by default, changed only by the operator. A protected channel without it is not picked up. When a listening channel is first found protected without it, one alert goes to the operator chat.
- **Marker:** a text message `#pickup {"token": …, "buttons": [[{"text", "url"}]]}` (`app/listener/marker.py`). The token is stored on the pickup. The webhook accepts a non-forward message only from the operator's active listener account, replying to a marker whose token belongs to one of the operator's pickups with messages still unmatched.
- **Source channel of the draft:** the listened channel's chat ID and username and the post's message ID, from the pickup.
- **Media:** downloaded to a temporary directory that is removed when the copy is sent or fails. Sizes are checked before anything is downloaded. Cap: 50 MB a file, a constant.
- **Failures:** file over the cap, text too long for the account, a refusal by Telegram: skipped at once. No answer in time: tried three times, then skipped. Each skip settles the pickup (it is not picked up again) and sends a note in the master channel. FloodWait, an ended session and an unreachable Telegram behave as for forwards.
- **Server setting:** `LISTENER_COPY_PROTECTED` (default true), in `render.yaml` and `.env.example`.
- **Schema:** three additive columns, on the `migration` branch (ticket 01).

## Testing Decisions

Seam as before: the webhook and the fake listener (`tests/fake_mtproto.py`), real Postgres, the fake Telegram API. The fake gains protected chats, copies (recorded like forwards, with the marker), files with sizes, and `bot_updates` for a copy: messages with no forward origin that reply to the marker. Each ticket lists its cases.

## Done when

With a protected test channel switched to *Copy protected posts*: a text post, a photo post with a URL button, and an album each produce a draft in the master channel that matches the source; a video over 50 MB produces a skip note; a channel that turns protection on stops being picked up, with one alert; an unprotected channel still forwards as before; and the user manual's three statements that protected channels can't be listened to are corrected.

## Out of Scope

- Sending one protected post by hand (a post link sent to the bot).
- Following edits and deletions (ADR-0009, `.scratch/follow-the-source/`): it sends edits through the same seam when it is built.
- Per-operator control of copying; forwards ahead of copies in the line.
- Telling a single protected message apart from a protected channel.

## To verify (assumed, ADR-0013)

- Every item of an album sent as a reply carries the marker in the bot's update. Fallback: the token in each item's caption.
- A protected post's media can't be sent again by reference.
