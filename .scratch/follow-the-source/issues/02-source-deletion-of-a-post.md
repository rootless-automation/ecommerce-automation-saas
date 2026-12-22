# 02 — A source deletion removes the post everywhere

**What to build:** The followed-post record, and the first change that uses it: when a source deletes a followed single post, it is deleted from every destination channel and the master channel, a waiting draft is dropped, and the bot's message becomes a deletion record. See `../spec.md` and ADR-0009.

**Blocked by:** nothing.

**Status:** ready-for-agent

## The record

- [ ] Schema, on the `migration` branch (additive): the `followed_posts` table as in the spec ("Record").
- [ ] The row is created when the webhook records the draft of a matched pickup (`drafts.record_forward`, `drafts.record_album_part`), with the pickup's source chat, message IDs, origin and pickup time. An album's parts make one row. A redelivered update makes none.
- [ ] A pickup that never reaches the bot has no row: skipped while its merchants' connections are expired, given up in the line, not copied, or refused by Telegram.
- [ ] The row follows its draft: shown (`review._show`, `publishing.post_auto_published`), held (`review._hold`: nothing is shown any more), hand-edited (`review.handle_edit`), rejected (`review._act`), skipped whole (`review._skip`: `dropped`), dropped while held (`master_channel.release_held`: `dropped`), finished (`publishing.finish`).
- [ ] `publishing.finish` copies each `sent` delivery's channel and message IDs before the draft is deleted, and notes the channels left `unknown`. Published or partly published or unconfirmed: `published`. Failed everywhere: `dropped`.
- [ ] `publishing.auto_result_job` records the message IDs of the post and result line it sends on the row (`finish` hands it the row's ID), so an auto-published post shown late can still be edited and deleted.
- [ ] The row keeps its remembered post's ID, since `remembered_posts.draft_id` is null once the draft is deleted (ticket 08 needs it).
- [ ] `/tick` prunes rows past the follow window (a server setting, 48 hours, so tests can shorten it). Matching must not depend on `listener_pickups`, which is pruned sooner.

## The deletion

- [ ] `Client.listen` gains a callback for deleted posts; the fake listener gains deleting a post. The runtime passes on deletions of the operator's followed posts; others are ignored, as are all once the operator is off the allowlist.
- [ ] Published post: deleted in each destination channel it was sent to and that the operator still has, then in the master channel; the result line or review summary is edited into the deletion record ("Deleted by the source (*Channel*). Removed from 3 destination channels."), naming each channel where it failed and each whose delivery was `unknown` ("may still be there: check the channel").
- [ ] Waiting draft, shown: the draft is deleted, its post is deleted from the master channel, and its summary becomes the record, with no buttons. Its remembered post gets the outcome of ticket 08, never `rejected`: until ticket 08 is built, `skipped`, which does not count either.
- [ ] Waiting draft, held or not yet shown: the draft is deleted. The record is sent as a plain message in the master channel naming the source channel, or dropped when there is no usable master channel.
- [ ] Rejected or dropped post: nothing happens.
- [ ] Collecting, converting or publishing: the deletion comes back when that has finished, then applies.
- [ ] Hand-edited posts are deleted like any other.
- [ ] Jobs on the `publishing` queue. Each deletion takes a turn from the limiter of its channel (`rate_limiter` for destinations, `master_rate_limiter` for the master channel). Temporary Telegram errors are retried like deliveries; permanent ones are named in the record. A message that is already gone counts as deleted.

## Tests

- [ ] Published to three channels → three deletions, master post gone, record reads right.
- [ ] One channel refuses → named. One delivery was `unknown` → named as "may still be there".
- [ ] Waiting draft → dropped, and Publish now no longer works.
- [ ] Held draft → dropped, record as a plain message once the master channel works; none without one.
- [ ] Rejected → no calls. Skipped whole → no calls. Failed everywhere → no calls.
- [ ] Deletion during publishing → applied after.
- [ ] Hand-edited → deleted.
- [ ] Auto-published while the master channel had no turn (shown by `auto_result`) → its post and result line are still found and removed.
- [ ] Post older than the window → ignored.
- [ ] A deletion in a listened channel of a post never picked up, and of one whose pickup never reached the bot → ignored.
- [ ] A hand-forwarded post → never followed.
- [ ] The same deletion heard twice → applied once.

## Comments

**2026-12-22 — Checked against the code.** Changed since 2026-12-06, when this was written:

- The row is created when the bot records the draft, not at pickup. Since the line of forwards (2026-12-08) and protected channels (2026-12-20), a pickup can end without ever reaching the bot.
- A `dropped` state, for posts the system let go with nothing published: skipped whole (Freebie and Social links, 2026-12-10), held too long, failed everywhere.
- "Dropped as if rejected" is gone. A rejected post counts as decided for Duplicates (ADR-0011), and a corrected repost must not be held (user story 5).
- `auto_result_job` records what it sends. It shows an auto-published post after the draft is deleted, and recorded nothing.
- `unknown` deliveries are named in the record: they have no message IDs to delete.
- Limiters and queue named: there are two limiters and four queues now.
