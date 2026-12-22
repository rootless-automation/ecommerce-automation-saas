---
Status: accepted (2026-12-06). To build: `.scratch/follow-the-source/`. Changes ADR-0006's "edits after the decision are ignored" for edits made by the source, and ADR-0008's "every outcome of the earlier post counts except failed" for posts their source deleted. Refined on 2026-12-22 for what was built after it (ADR-0011, ADR-0013, ADR-0014, the line of forwards, skipped posts): see "Refined on 2026-12-22". Nothing of it is built yet. The points under "To verify" are not yet tested.
---

# A post picked up from a listened channel follows its source for 48 hours

Source channels correct and withdraw their deal posts: a wrong price is edited, a sold-out deal is deleted. Until now a post left the system's reach the moment it was published, so the operator's readers kept the stale copy. The client asked for both changes to carry through automatically. From now on a post picked up from a **listened channel** is a **Followed post** for 48 hours from pickup: when its source edits it, the edit is converted again and applied in place in the **master channel** and every **destination channel**; when its source deletes it, it is deleted from all of them.

This gives the owner of a source channel some control over what is in the operator's destination channels. That is the point of the feature, and the reason for the per-channel switch and for the rule that a hand edit wins.

## Decisions

- **Only listener pickups are followed.** A post forwarded by hand has no live connection to its source.
- **The follow window is 48 hours from pickup, fixed.** Deal posts are corrected within hours, the record of followed posts stays bounded, and the Bot API documents a 48-hour limit on deleting messages (see "To verify").
- **A source edit is applied without asking, in both approval modes, when the converted edit is clean** (no **failed links**, within the length limit). An edit that is not clean changes nothing that is published and leaves a note under the post in the master channel with the reason.
- **A source edit to a draft still waiting replaces its content** and redraws its review summary. The draft keeps waiting: it does not auto-publish even if the edit made it clean, and its **Duplicate** status is not checked again. A draft that started waiting leaves only by the operator's press.
- **A hand edit wins over later source edits**, before and after publishing. The source edit is not applied, and a note under the master post says so. Nothing can merge the two versions.
- **A source deletion always applies**, to hand-edited posts too. The post is deleted from every destination channel and from the master channel, and a draft still waiting is dropped as if rejected.
- **The master channel keeps a one-line deletion record**: the bot's message under the post (review summary or result line) is edited to say the source deleted the post and how many destination channels it was removed from, naming any channel where the deletion failed.
- **An edit to a post that was never picked up is ignored**, including one that adds a merchant link to a post that had none. An edit that removes every merchant link from a followed post (such as "Sold out") is clean and is applied.
- **Followed posts are checked against their source on every reconnect and on a slow timer**, by asking for them by message ID: a missing post is a deletion, a newer edit time is an edit. A change found this way takes the same path as one heard live.
- **Album changes are mirrored item by item, by position.** A caption edit is converted and applied; a replaced photo or video is replaced; a deleted item is deleted, and if it carried the caption, the caption moves to the first remaining item. Deleting every item is a deletion of the post.
- **Each listened channel has a "Follow edits and deletions" switch, on by default.** Switching it off stops following from that moment; what is published stays as it is.
- **A post deleted by its source is forgotten for Duplicate purposes**, so a corrected repost is a new post and takes the channel's approval mode. A post the operator rejected is still remembered.
- **Smaller rules.** A rejected draft is finished: later changes to its source do nothing. A change that arrives while the draft is converting or publishing is applied when that finishes, and of several quick edits only the latest is applied. A change reaches only the destination channels the post was sent to and that the operator still has. A temporary Telegram error is retried like a delivery; a permanent one is named in the master channel. Edits do not count toward the **auto-publish limit**.

## Considered Options

- **Follow a post forever, or for 30 days**: rejected. The record grows without limit and a late deletion may be refused by Telegram anyway.
- **In Manual mode, hold a source edit behind an "Apply edit" button**: rejected. The client asked for edits to happen automatically, and a second approval for every price fix defeats that. The cost accepted: a destination post can change to wording the operator never saw, though its links are still only the operator's affiliate links or clean URLs.
- **Auto-publish a waiting draft that a source edit made clean**: rejected. A draft could go out while the operator is looking at it.
- **The source always wins over a hand edit**: rejected. It silently destroys work the operator did on purpose.
- **Delete the bot's message in the master channel too**: rejected. Posts that vanish without a record look like lost data, and a failed deletion in a destination channel would have nowhere to be shown.
- **Treat an edit that adds a merchant link as a new pickup**: rejected. It can publish a post that is hours old as if it were new, and needs a second rule and a second time limit.
- **Live events only, no re-check**: rejected. Every redeploy and every expired listener connection would leave a gap in which a dead deal stays published and nobody is told.
- **Albums: caption edits and whole-album deletions only**: rejected, although it is less to build; a deleted item would stay published.
- **No switch**: rejected. The operator's only defence against a source that clears its channel or rewrites old posts would be to stop listening to it.
- **Keep remembering a source-deleted post for Duplicates**: rejected. Sources often correct a post by deleting and reposting it; the repost would be held as a Duplicate of a post that no longer exists, leaving the destination channels with neither version.

## Consequences

- A draft and its deliveries are deleted when publishing finishes, so a followed post needs its own record that outlives the draft: the source's chat and message IDs, the message IDs in the master channel and in each destination channel, the version last applied, and whether it was hand-edited. It is pruned once past the follow window. A new table, written on the `migration` branch.
- The listener gains two kinds of event (edited, deleted) and the re-check. An edited post is forwarded to the bot again, as a new post is (ADR-0005), so that the bot has the text, entities and media `file_id`s to convert and send.
- The listener's pickup records are pruned on their own timer today; matching an edit or deletion to its post must not depend on a pickup that has been pruned.
- Telegram marks an edited channel post as "edited", so readers can see that a destination post changed.
- The bot needs the right to edit and delete its posts in each destination channel for as long as posts there are followed. Losing it shows up as a named failure in the master channel, not as an alert of its own.

## Refined on 2026-12-22

The decisions above stand. The code changed under them between 2026-12-06 and 2026-12-22, and these points say how they apply now. The spec has the detail.

- **A post is followed from the moment the bot records it as a draft**, not from its pickup. A pickup can now end without reaching the bot (skipped while its merchants' connections are expired, given up in the line of forwards, not copied, refused), and there is nothing of such a post to edit or delete. The 48 hours still run from the pickup.
- **A post the system let go with nothing published is finished**, like a rejected one: a post skipped whole (only a Freebie link, or nothing left once its links are removed), a draft held longer than the catch-up window, and one whose publishing failed in every destination channel. Later changes to its source do nothing, and an edit does not bring it back.
- **A waiting draft dropped by a source deletion is not "rejected" for Duplicates.** Since ADR-0011 a rejected post counts as decided; a post its source deleted, waiting or published, gets an outcome of its own that does not count. The notes on other waiting drafts that named it are brought up to date, as after any decision.
- **What is remembered for Duplicates follows an applied edit.** If the edit changes the post's products, the remembered post takes the new ones. The draft's own Duplicate mark is still not checked again.
- **An edit reaches the bot through the line of forwards**, like a new post, forwarded or as a Copy (ADR-0013), one message at a time: an edited item of an album is sent alone. The webhook knows it by a record of the edit, never by a pickup, and never makes a draft of it. An edit of a protected channel's post that can't be copied is not applied, with a note; a deletion applies either way.
- **An edit that leaves nothing to publish is not applied**, with a note. A "Sold out" edit is applied as long as text or media is left.
- **A delivery whose outcome is unknown can't be followed**: it has no message to edit or delete. An edit skips its channel, and a deletion record names it.
- **Cartup, the second merchant (ADR-0012), changes nothing here.** An edit is converted by whichever merchant its links belong to.

## To verify

- Whether the bot can delete its own channel posts near or past 48 hours. This decides whether the follow window could ever be made longer.
- Whether one item of a published album can be replaced through the Bot API with a re-forwarded file.
- Whether deletions in small basic groups reach the listener with the chat they happened in. If not, those groups rely on the timed re-check.
- Added on 2026-12-22, listed in `.scratch/follow-the-source/issues/01-verify-telegram-limits.md`: whether a second forward of an edited post shows the bot the same origin and the edited content; whether edits and deletions are reported for protected channels; whether the Bot API's edits and deletions count toward its send limits.
