# Spec: Follow the source — source edits and deletions carry through to published posts

Status: ready-for-agent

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

## Implementation Decisions

- **Record:** a new table of followed posts, one row per pickup, that outlives the draft: operator, listened channel, the source's chat ID and message IDs, the draft while there is one, the master channel chat and the post's and the bot's message IDs there, per destination channel the message IDs sent, the source's edit time last applied, hand-edited, state (waiting, published, rejected, deleted), pickup time. Indexed on (source chat ID, message ID) for matching events. Additive, on the `migration` branch. Pruned by `/tick` past the follow window.
- **Filling it:** the row is created at pickup (`listener/pickups.py`) and updated where the draft is shown (`review._show`, `publishing.post_auto_published`), hand-edited (`review.handle_edit`), rejected (`review._act`) and finished (`publishing.finish`, which copies each sent delivery's channel and message IDs before the draft is deleted).
- **Hearing changes:** `listener/mtproto.py` `Client.listen` gains callbacks for edited and deleted posts (Telethon `events.MessageEdited`, `events.MessageDeleted`). The runtime matches them to followed posts of that operator and ignores the rest.
- **An edit's content:** the listener forwards the edited post to the bot again (ADR-0005), marked so the webhook routes it to the followed post, not to a new draft. It goes through the same seam as a new post, so an edit in a **Protected channel** is sent as a **Copy** (ADR-0013); an edit that changes only the text of a copied post sends the text alone, and the bot keeps the media it has. It is processed by the existing link pipeline into publishable content without creating a draft that could be published twice.
- **Applying:** jobs, through the existing Telegram rate limiter and with the delivery retry rules. Text by `edit_message_text` / `edit_message_caption`; media needs `editMessageMedia` (new in `telegram/client.py`); deletion by `delete_message`.
- **Ordering:** changes to one followed post are applied one at a time under a row lock; a change arriving while its draft is converting or publishing waits for that to finish; a newer edit replaces an older one not yet applied; a deletion beats any pending edit.
- **The bot's own edits:** Telegram may report the bot's edit of the master post back as `edited_channel_post`. `review.handle_edit` must not take that for a hand edit.
- **Switch:** a column on `listened_channels`, default on, shown in the portal next to the approval mode.
- **Duplicates:** a source deletion gives the post's `remembered_posts` row an outcome that does not count, like `failed`.

## Testing Decisions

Seam as for duplicates: the webhook and the fake listener (`tests/` fake `Mtproto`), real Postgres, the fake Telegram API recording calls. Each ticket lists its cases.

## Out of Scope

- Following posts forwarded by hand.
- A follow window longer than 48 hours, or one the operator sets.
- An "Apply edit" approval step.
- Treating an edit that adds a merchant link as a new pickup.
