# 01 — Only a decided post blocks, checked again at the moment of publishing

**What to build:** A listened post is a Duplicate only of a post with the same products that was decided within the Duplicate window (published, partially published, unconfirmed, rejected) or is being published right now. A waiting post blocks nothing. The check runs at arrival and again at the instant a listened draft is about to auto-publish, so a deal is never auto-published twice. The window runs from the decision. See `../spec.md` and ADR-0011.

**Blocked by:** nothing.

**Status:** done

- [x] No schema change expected: *publishing* is a new value of `remembered_posts.outcome`. If one turns out to be needed, write it on the `migration` branch (additive) and merge it in.
- [x] What counts as an earlier post: same operator, same fingerprint, not the draft's own row; outcome *publishing*, or published / partially published / unconfirmed / rejected with `decided_at` inside the operator's Duplicate window. The most recent by decision time is named. Waiting, failed and skipped never count.
- [x] `duplicates.spot` uses that rule. It still records every post and checks listened posts only. It no longer writes "waiting since".
- [x] A draft that starts publishing, by press or automatically, takes the deal: its remembered post becomes *publishing* with the decision time now, in the transaction of `publishing.start`. The final outcome and time replace it at the end, as today.
- [x] In `review._auto_publish`, for a listened draft, before a slot of the auto-publish limit is taken: under the operator's `users` row lock (`FOR NO KEY UPDATE`), look for a post that counts. Found → the draft is a Duplicate with the note and goes to review, no slot taken. Not found → it starts publishing under the same lock.
- [x] The note for a post being published: "Same products as a post from *X*, being published now" (ticket 02 replaces it with the result).
- [x] A hand forward is not checked at arrival or at publishing. A press is never checked.
- [x] With the Duplicate window off, nothing is checked at either point.
- [x] `duplicates.prune`: a decided post goes once its decision is older than `duplicate_memory_keep_seconds`; a waiting one once it is that old and its draft is gone.
- [x] Tests (seam: webhook and fake listener, real Postgres; `tests/test_duplicates.py`):
  - the reported case: c-1 Manual, post waits; c-2 Auto, same products → auto-publishes, with no note;
  - earlier post waiting, copy from a Manual channel → a normal draft, no note;
  - earlier post published, partially published, unconfirmed, rejected → the copy is held with the matching note; failed everywhere → not held;
  - two Auto copies racing at the moment of publishing → exactly one publishes, the other is held and takes no slot;
  - a waiting draft is published by press while a copy is converting → the copy is held; the same with Reject;
  - first copy falls back to review on a failed link, second copy clean → the second publishes;
  - window from the decision: arrival at 0 h, published at 29 h, copy at 30 h with a 24 h window → held; copy 25 h after the decision → not held;
  - a held copy left waiting does not extend the window; one that is published does;
  - a hand forward on Auto of a deal just published → publishes;
  - a post decided days after it arrived survives pruning for a full window; a waiting post whose draft exists is not pruned;
  - the tests of the old rule ("waiting since", every copy restarting the window) rewritten to the new one.

## Comments

**2026-12-14 (implemented, branch `feature/duplicates-of-decided-posts-only`):**

- **Schema:** none. `remembered_posts.outcome` takes a new value, `publishing`; one Alembic head (0026), as before.
- **What counts** (`app/duplicates.py` `_decided`): the operator's most recent row with the fingerprint, not the draft's own, that is `publishing`, or published / partially published / unconfirmed / rejected with `decided_at` inside the window. Used at arrival (`spot`), at the moment of auto-publishing (`already_decided`) and for the notes (ticket 02).
- **Taking the deal** (`take`): called by both callers of `publishing.start` (the press in `review._act`, and `review._auto_publish`), in their transaction: the row becomes `publishing` with `decided_at` now, and the operator's `users` row is locked `FOR NO KEY UPDATE` until the commit.
- **The check at auto-publishing** (`already_decided`, from `review._auto_publish`): after the destination-channel check and before a slot of the limit is taken. It locks the operator's row first, so it waits for a `take` in progress. A draft that loses is committed as a Duplicate and shown for review.
- **`spot` no longer locks the operator's row:** two waiting posts are both first ones now, and which of them publishes is decided at `already_decided`.
- **Window off:** nothing is checked at either point, and no notes are written or removed.
- **Pruning** (`prune`): by `decided_at`; a row never decided goes once it is old and its draft is gone.
- **Race test:** on `already_decided` and `take` with two sessions, as the old one was on `spot`. Through the jobs it is covered by a press landing while a copy says "Converting…" (`test_a_copy_converting_while_the_waiting_post_is_decided_is_held`).
- **Changed tests elsewhere:** `tests/test_freebie_links.py` had one test asserting "waiting since"; it now expects the clean copy to publish.
- Tests: `tests/test_duplicates.py` (23). Full suite 622 passed; mypy and ruff clean.
