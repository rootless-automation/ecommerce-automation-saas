# Spec: Follow the source — source edits and deletions carry through to published posts

Status: ready-for-agent

Checked against the code on 2026-12-22 (`main` at `68d003b`, Alembic head `0027`). Not started: nothing of this feature is in the code. If the code has moved on since, read "Where the code stands" first and correct what no longer holds before building.

## Problem Statement

Source channels correct and withdraw their deal posts: a wrong price is edited, a sold-out deal is deleted. A post leaves the system's reach the moment it is published (the draft and its deliveries are deleted), and the listener hears only new posts. So the operator's master channel and destination channels keep the stale copy. The client asked for both changes to carry through automatically, before and after publishing.

## Solution

A post picked up from a **listened channel** is a **Followed post** for the **Follow window** (48 hours from pickup). A **Source edit** is converted again and applied in place in the master channel and every destination channel; a **Source deletion** removes the post from all of them and leaves a **Deletion record** in the master channel. The decisions and their reasons are in `docs/adr/0009-published-posts-follow-their-source.md`; the terms are in `CONTEXT.md` under "Following the source". This spec does not repeat them.

## User Stories

### Source deletion

1. As an operator, I want a post its source deleted removed from every destination channel and from my master channel, so that my readers don't act on a dead deal.
2. As an operator, I want a draft still waiting dropped when its source deletes the post, so that I can't publish a dead deal.
3. As an operator, I want one line left in my master channel saying the source deleted the post and where it was removed from, naming any channel where that failed, so that I can tell a deletion from lost data and clean up by hand.
4. As an operator, I want a deletion to apply to a post I edited by hand too.
5. As an operator, I want a corrected repost after a deletion treated as a new post, not held as a Duplicate.

### Source edit

6. As an operator, I want a source's edit converted with my affiliate links and applied to the published post everywhere without my press, in Manual and in Auto-publish channels.
7. As an operator, I want an edit that has a failed link or is too long to change nothing, with a note in my master channel saying why.
8. As an operator, I want a waiting draft to show the source's latest version and keep waiting for me.
9. As an operator, I want my hand edit kept when the source edits later, with a note that the source's edit was not applied.
10. As an operator, I want a "Sold out" edit that removes the links applied like any other.
11. As an operator, I want an edit to a post that was never picked up ignored.

### Albums

12. As an operator, I want a changed caption, a replaced photo and a deleted item of an album mirrored one by one, and the caption kept when its item is deleted.

### Reliability and control

13. As an operator, I want changes made while the listener was disconnected found when it reconnects, and missed events found by a regular check.
14. As an operator, I want a *Follow edits and deletions* switch on each listened channel, on by default, so that I can stop one source from changing my channels.
15. As an operator, I want posts older than 48 hours left alone.

## Where the code stands

What this feature builds on, as it is on the date above. Module paths are under `backend/app/`.

- **Merchants.** Two adapters are enabled for every operator: Daraz and Cartup (`links/merchants.py` `enabled_adapters`). Nothing here is merchant-specific: an edit goes through the link pipeline whatever its links are. Product, Page and Shop links are converted; Freebie links, Social links and links back to the source channel are taken out (`links/pipeline.py`).
- **A post reaches the bot through the line of forwards.** `listener/pickups.py` `ForwardLine` sends each operator's `listener_pickups` rows to the bot one at a time, oldest first, with a gap, and waits out FloodWaits. It forwards, or sends a **Copy** when the channel is protected (ADR-0013): a marker message with a token (`listener/marker.py`), then the post as a reply to it.
- **The webhook knows a listened post by its pickup.** `match_forward` matches a forward on the origin recorded at pickup, `match_copy` matches a copy on the marker's token; each pickup message is matched once. A forward from a listener account that matches nothing becomes a draft forwarded by hand. `listener_pickups` is unique on (operator, chat, first message ID) and pruned after a day.
- **Not every pickup becomes a draft.** A pickup can be skipped because its merchants' connections are expired, given up after waiting in the line longer than the catch-up window, skipped because it can't be copied, or dropped when Telegram refuses the forward. None of these reaches the bot.
- **Not every draft is shown.** `review._skip` deletes a draft with nothing to publish (`Skip.ONLY_FREEBIE`, `Skip.NOTHING_LEFT`) and leaves only a note. A draft without a usable master channel is `held` and shown nowhere; `master_channel.release_held` posts it later or drops it.
- **Where a post's message IDs are known.** In the master channel: `review._show` (reviewed drafts) and `publishing._Publisher.post_auto_published` (auto-published), on `drafts.preview_message_ids` and `summary_message_id`. An auto-published draft the master channel had no turn for is shown later by `publishing.auto_result_job`, after the draft is deleted; that job records nothing today. In destination channels: `deliveries.message_ids`, deleted with the draft in `_Publisher.finish`.
- **Duplicates.** `duplicates.py`: each post with product keys has a `remembered_posts` row whose `outcome` follows its draft (`take`, `settle`). Only the outcomes in `_DECIDED` (published, partially published, unconfirmed, rejected), or `publishing`, make a later listened post a Duplicate (ADR-0011). When a deal's standing changes, `decided` queues `renote_duplicates`, which rewrites the note on the operator's other waiting drafts. After the draft is deleted the remembered row's `draft_id` is null.
- **Sending to Telegram.** Two rate limiters in the job context: `rate_limiter` for destination channels and `master_rate_limiter` for master channels (`telegram/rate_limit.py`, `take_turn`, `MustWait`). Four job queues, each with its own worker (`jobs.py`): `conversion`, `publishing`, `results`, `default`. Jobs for one draft share a lock (`_draft_lock`).
- **The Bot API client** (`telegram/client.py`) has `edit_message_text`, `edit_message_caption` and `delete_message`. It has no `editMessageMedia` and cannot send a message as a reply. `telegram/media.py` `Media` keeps a file's `kind` and `file_id` only.
- **Conversion is tied to a draft.** `links/conversion.py` `Converter.convert` reads and writes `link_results` rows by draft ID. A published post has no draft.
- **Hand edits.** `review.handle_edit` takes an `edited_channel_post` in the master channel for a hand edit of a ready draft, unless it changes nothing (`_same_post`).
- **Not built yet, though the glossary names them:** text to strip, the footer, and the operator's choice of enabled merchants. This feature does not wait for them.
- **Tests.** `backend/tests/`: `fake_mtproto.py` (the listener's Telegram, which has no edits or deletions yet), `fake_telegram.py` (the Bot API, recording calls), `fake_daraz.py`, `fake_affise.py` (Cartup), and real Postgres.

## Implementation Decisions

- **Record:** a new table `followed_posts`, one row per listened post that became a draft, which outlives the draft. It holds: operator, listened channel, the source's chat ID and message IDs in order, the origin the bot sees on a forward of it (as `listener_pickups` records it), the draft while there is one, the post's remembered-post ID if it has one, the master channel chat with the post's and the bot's message IDs there, per destination channel the message IDs sent, per item what tells a media change from a text change (the listener's media ID and the bot's `file_unique_id`), which album items remain, the source's edit time last applied, hand-edited, whether the hand-edit note was sent, state, pickup time. Indexed on (operator, source chat ID) for matching events. Additive, on the `migration` branch. Pruned by `/tick` past the follow window.
- **When a post starts being followed:** when the webhook records the draft of a matched pickup (`drafts.record_forward`, `drafts.record_album_part`), not at pickup. A pickup that never reaches the bot is never followed, and there is nothing of it to edit or delete. The follow window still runs from the pickup time, which is copied to the row. Matching a later change uses this row only, never `listener_pickups`.
- **States:** `waiting` (the draft exists; its own status says whether it is collecting, converting, held, ready or publishing), `published` (the draft finished and at least one delivery was sent or may have been), `rejected` (the operator's press), `deleted` (by the source), `dropped` (the system let it go with nothing published: skipped whole, held longer than the catch-up window, or failed in every destination channel). Changes to a rejected, deleted or dropped post do nothing.
- **Filling it:** created in the webhook as above; updated where the draft is shown (`review._show`, `publishing.post_auto_published`), held (`review._hold` clears what was shown), hand-edited (`review.handle_edit`), rejected (`review._act`), skipped (`review._skip`), dropped while held (`master_channel.release_held`) and finished (`publishing.finish`, which copies each sent delivery's channel and message IDs before the draft is deleted). `publishing.auto_result_job` records the IDs of what it sends on the row; `finish` hands it the row's ID.
- **Deliveries that are not `sent`:** a `failed` delivery's channel has nothing to follow. An `unknown` one has no message IDs: an edit skips it, and a deletion record names it as "may still be there: check the channel".
- **Hearing changes:** `listener/mtproto.py` `Client.listen` gains callbacks for edited and deleted posts (Telethon `events.MessageEdited`, `events.MessageDeleted`). The runtime matches them to the operator's followed posts by source chat and message ID and ignores the rest. An edit is not filtered on having a merchant link (a "Sold out" edit has none), nor skipped because a merchant connection is expired. Changes are ignored once the operator is off the allowlist (`pickups.may_use_bot`).
- **An edit waits in the line of forwards.** A new table `followed_post_edits` holds one row per followed post and source message with an edit not yet applied: the source's edit time, when it was asked for, when the latest send started, the copy token, the IDs of what was sent in the listener's chat with the bot, whether the bot has matched it, and the edited content once the bot has it. A newer edit of the same message replaces the row. `ForwardLine` sends waiting edits with waiting pickups, oldest first, by the same forward-or-copy choice, gap and FloodWait rules. An edited message is sent alone, also when it is one item of an album. An edit is not given up after the catch-up window as a pickup is: it waits as long as its post is followed. An edit of a post whose pickup has not been sent yet needs no row: the pickup sends the current version.
- **The webhook routes an edit by that row.** `match_forward` and `match_copy` look for a pickup first, as today. Finding none, they look for a waiting edit of the operator's whose send started within `listener_pickup_match_seconds`: a forward by the origin recorded on the followed post, a copy by the marker's token. A match stores the content on the edit row and queues its conversion; it never makes a draft. The listener's own messages are deleted from its chat with the bot as a pickup's are.
- **Protected channels (ADR-0013):** an edit in a protected channel is sent as a Copy while its posts are copied. An edit that changes only the text of a copied post sends the text alone (the listener's media ID is unchanged), and the bot keeps the media it has. If the channel is protected and its posts are not copied when the edit comes, or the copy can't be made (`CannotCopy`), the edit is not applied and a note says why. A deletion needs no content and applies either way.
- **Converting an edit:** the content goes through `links/pipeline.process` and the merchant conversion as it is when the edit arrives, with the operator's affiliate link cache, the merchant pacer and the expiry handling unchanged. For a draft still waiting, the draft's `link_results` are replaced. For a published post there is no draft, so the conversion in `links/conversion.py` has to work on links that have no `link_results` rows; no draft is created for it. Runs on the `conversion` queue.
- **Clean, for an edit:** no failed links, within Telegram's length limit (`drafts.fits_telegram`), something left to publish (not `Skip.NOTHING_LEFT`), and the Freebie rules in tickets 03 and 04. A Duplicate mark plays no part.
- **Applying:** jobs on the `publishing` queue with the delivery retry rules. Each edit or deletion in a destination channel takes a turn from `rate_limiter`, and each in a master channel from `master_rate_limiter`, as a send does. Text by `edit_message_text` / `edit_message_caption`; media needs `editMessageMedia` (new in `telegram/client.py`); deletion by `delete_message`. A message already as it should be ("message is not modified", "message to delete not found") counts as done, so a job run twice is harmless.
- **Notes:** on a draft still waiting, a line in `review_note`, shown at the top of the review summary (`redraw_summary`). On a published post, a short message in the master channel sent as a reply to the post (replying is new in `telegram/client.py`), in its turn. If the post was never shown in the master channel, a note or a deletion record is sent as a plain message naming the source channel, and dropped when there is no usable master channel, as a skip note is.
- **Ordering:** changes to one followed post are applied one at a time under a row lock; a change arriving while its draft is collecting, converting or publishing comes back when that has finished, as `publish` comes back for a delivery still sending; a newer edit replaces an older one not yet applied; a deletion beats any pending edit and removes its edit rows.
- **The bot's own edits:** Telegram may report the bot's edit of the master post back as `edited_channel_post`. `review.handle_edit` must not take that for a hand edit: the draft's content is updated before the post is edited, so the report changes nothing.
- **Switch:** a column on `listened_channels`, default on, shown in the portal with the approval mode and *Copy protected posts*.
- **Duplicates:** a source deletion gives the post's `remembered_posts` row a new outcome, `source_deleted`, which is not one of the decided outcomes, and queues `renote_duplicates` so that other waiting drafts lose a note that named the deleted post. A waiting draft dropped by a source deletion gets this outcome too, never `rejected`. An applied edit that changes the post's products replaces the row's fingerprint, so what is remembered is what was published; the draft's own Duplicate mark and note are not checked again (ADR-0009).

## Testing Decisions

Seam as for duplicates and protected channels: the webhook and the fake listener (`tests/fake_mtproto.py`, which gains edits, deletions and the lookup by ID), real Postgres, the fake Telegram API recording calls (it gains `editMessageMedia` and replies). Each ticket lists its cases. At least one edit case uses a Cartup link (`tests/fake_affise.py`), so that both merchants are covered.

## Out of Scope

- Following posts forwarded by hand.
- A follow window longer than 48 hours, or one the operator sets.
- An "Apply edit" approval step.
- Treating an edit that adds a merchant link as a new pickup. The same goes for a post that was skipped whole or never reached the bot: a later edit does not bring it back.
- Text to strip and the footer. When they are built, an edit takes them like any post.
