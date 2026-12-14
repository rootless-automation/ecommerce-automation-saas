# Spec: Duplicates — only a decided post blocks a copy

Status: ready-for-agent

## Problem Statement

The operator has three listened channels, c-1, c-2 and c-3, all on *Manual*. A post arrives from c-1 and waits in the master channel; the operator ignores it. Later they set c-2 to *Auto-publish when clean*. The same deal arrives from c-2 and, instead of publishing, waits with "Same products as a post from c-1, waiting since…". The operator wants it published automatically although they ignored the first copy, and wants every later copy of that deal, from any of the three channels, kept out of the destination channels once it has been published.

Today (ADR-0008, `.scratch/duplicates/`) an earlier post that is still waiting counts, so one ignored draft blocks every copy for the whole **Duplicate window**.

## Solution

A listened post is a **Duplicate** only of a post with the same products that was **decided** within the Duplicate window: published, partially published, possibly published (unconfirmed), rejected, or being published at that moment. A post that is only waiting blocks nothing. Because the earlier post can be decided between a copy's arrival and its auto-publishing, the check also runs at the instant of auto-publishing. When a deal is decided, the operator's other waiting drafts with the same products get the note. See ADR-0011 and the **Duplicate** and **Duplicate window** terms in `CONTEXT.md`.

## User Stories

### What blocks a copy

1. As an operator, I want a clean post from an *Auto-publish when clean* channel to publish although the same deal is waiting, undecided, from another channel, so that an ignored draft doesn't stop a channel I set to auto.
2. As an operator, I want that to hold however long the earlier post has waited, a few seconds or several hours.
3. As an operator, I want a copy of a deal I published (to all, to some, or possibly) held for my decision, as today, so that my readers don't get it twice without my say.
4. As an operator, I want a copy of a deal I rejected held, as today, so that a deal I turned down isn't auto-published from another channel.
5. As an operator, I want a held copy to stay a draft with Publish now and Reject, so that I can still send a deal that came back at a better price.
6. As an operator, I want an earlier post whose publishing failed in every channel not to count, as today.

### The moment of publishing

7. As an operator, I want two copies arriving together from two Auto channels to give one published post and one held draft, never two published posts.
8. As an operator, I want a copy that was converting while I pressed Publish now on a waiting draft of the same deal to be held, not auto-published a moment after my press.
9. As an operator, I want the same when I pressed Reject while the copy was converting.
10. As an operator, I want the first copy that finishes converting clean to be the one that publishes, so that a copy stuck on a failed link doesn't hold back a clean one that arrived later.
11. As an operator, I want a copy held at the moment of publishing not to use up my auto-publish limit.
12. As an operator, I want a post I forward by hand never held, also when the deal was just published, so that a Re-forward stays a deliberate repost.

### The Duplicate window

13. As an operator, I want the window counted from when the earlier post was published or rejected, so that a post I published a day after it arrived still blocks copies for the full window.
14. As an operator, I want a held copy that I ignore not to extend the window, and one that I publish or reject to start it again.

### The note

15. As an operator, I want the note on a draft to mean that its deal was already decided, with where the decided post came from, what happened to it and when.
16. As an operator, I want no note on a copy of a post that is only waiting.
17. As an operator, I want the note to name the most recent decided post, so that I see my latest decision on that deal.
18. As an operator, I want every other waiting draft with the same products to get the note when I publish or reject one, or when one auto-publishes, so that I'm warned before pressing Publish now on a deal that already went out.
19. As an operator, I want those drafts to keep their buttons, and a press on Publish now to publish.
20. As an operator, I want a waiting draft I forwarded by hand to get that note too.
21. As an operator, I want a copy held while another was being published to say so, and then to show the result once it is known.
22. As an operator, I want the note removed when the publishing it refers to failed in every channel, so that no draft says a deal went out when it didn't.
23. As an operator, I want a draft that was held while another was publishing to stay in review when that publishing fails, not to publish by itself.

### Rollout

24. As an operator, I want drafts already waiting at the deploy left as they are, so that nothing old is published at deploy time.

## Implementation Decisions

- **Glossary and ADR:** `CONTEXT.md` (**Duplicate**, **Duplicate window**) and `docs/adr/0011-only-a-decided-post-makes-a-duplicate.md` are already updated; ADR-0008 points to ADR-0011.
- **No schema change.** `remembered_posts.outcome` is a string and takes one more value, *publishing*; `decided_at` exists; `drafts.duplicate` and `drafts.review_note` exist. If the build finds it needs one after all, it is written on the `migration` branch, additive only, and merged in (`docs/branching.md`).
- **What counts:** a remembered post of the same operator with the same fingerprint, not the draft's own, whose outcome is *publishing*, or is published, partially published, unconfirmed or rejected with a decision time inside the operator's Duplicate window. Waiting, failed and skipped do not count. The most recent by decision time is the one named.
- **Taking the deal:** when a draft starts publishing (`publishing.start`, reached by a press and by auto-publish), its remembered post becomes *publishing* with the decision time set to now, in the same transaction. Its final outcome replaces that at the end, with the time of the end, as today. A draft with no remembered post (no product keys) takes nothing.
- **The check at arrival** (`duplicates.spot`) stays where it is and uses the new "what counts". It still records every post, and still checks listened posts only.
- **The check at the moment of auto-publishing:** in `review._auto_publish`, for a listened draft, before a slot of the auto-publish limit is taken: lock the operator's `users` row `FOR NO KEY UPDATE` (as `spot` and `take_auto_publish_slot` do), look for a post that counts, and if there is one mark the draft a Duplicate with the note and send it to review. Otherwise the draft goes on to `publishing.start` under the same lock, so of two drafts exactly one takes the deal. A hand forward is not checked here.
- **Presses are not checked.** Publish now publishes, whatever the note says.
- **The note** (`review_note`): as today for a decided post ("Same products as a post from *X*, published at 10:05", "published to some channels at", "possibly published at", "rejected at", "as your forward"). New: "Same products as a post from *X*, being published now". "waiting since" is no longer written.
- **Notes follow the outcome:** whenever a remembered post changes outcome (starts publishing, finishes, is rejected), the operator's other drafts with the same fingerprint that are still waiting are looked at again: each gets the note for the most recent post that counts for it, or loses its Duplicate note when none does. A listened draft is also marked or unmarked as a Duplicate; a hand forward gets the note only. This runs as a job of its own, not inside the press or the publisher. A draft already shown has its review summary redrawn (`review.redraw_summary_job`); one still converting, or held for a missing master channel, shows the note when it is first posted. Another note on the draft (the auto-publish limit's) must survive this.
- **A draft shown for review stays in review:** unmarking a Duplicate after a failed publishing changes its note only. `_auto_publish` already refuses a draft that has a preview or a summary.
- **Pruning** (`duplicates.prune`, from `/tick`): a decided post is forgotten once its decision is older than the longest window allowed (168 hours); a waiting one once it is that old and its draft is gone. A waiting post whose draft still exists is kept, so its decision can be recorded.
- **Rollout:** no data change. Drafts held under the old rule keep their note and their place in review until they are decided, or until the notes of their deal are next looked at.
- **Unchanged:** the fingerprint, the Duplicate window setting and its off switch (off: nothing is checked at arrival or at publishing, and no notes are written; posts are still recorded), what a Duplicate looks like in review, the auto-publish limit, hand edits, **Source edits** and **Source deletions**, the listener, link conversion, the publisher and deliveries.

## Testing Decisions

- As before: tests drive the webhook and the portal API against real Postgres, with Telegram faked at the HTTP layer (`tests/fake_telegram.py`) and listened channels by `tests/fake_mtproto.py`. Prior art: `tests/test_duplicates.py`.
- The behaviours to cover are the user stories. The ones most likely to break: the two races (7 and 8; the first as the existing race test does, with two sessions on the check itself), the window counted from the decision (13), a failed publishing clearing notes without publishing anything (22, 23), and another note surviving next to the Duplicate note.
- Tests in `tests/test_duplicates.py` that assert the old rule are rewritten, not deleted: "waiting since" (now: no note, and the copy auto-publishes), and the window restarting on every copy (now: only on a decided one).

## Out of Scope

- Dropping or skipping a copy without a draft.
- A grace period for a waiting post.
- Closing a waiting draft automatically when a copy of it publishes.
- Checking posts forwarded by hand, or presses.
- Releasing or re-noting drafts held before the deploy.
- A Duplicate setting per listened channel.

## Further Notes

- The user manual's "Duplicates" section (`docs/user-manual.md`) describes the old rule and is rewritten in ticket 03.
- Worth telling the operator: with one channel on Auto, a deal waiting from a Manual channel can go out from the Auto one before they decide on it.
