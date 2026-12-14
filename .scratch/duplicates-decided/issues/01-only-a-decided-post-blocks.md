# 01 — Only a decided post blocks, checked again at the moment of publishing

**What to build:** A listened post is a Duplicate only of a post with the same products that was decided within the Duplicate window (published, partially published, unconfirmed, rejected) or is being published right now. A waiting post blocks nothing. The check runs at arrival and again at the instant a listened draft is about to auto-publish, so a deal is never auto-published twice. The window runs from the decision. See `../spec.md` and ADR-0011.

**Blocked by:** nothing.

**Status:** ready-for-agent

- [ ] No schema change expected: *publishing* is a new value of `remembered_posts.outcome`. If one turns out to be needed, write it on the `migration` branch (additive) and merge it in.
- [ ] What counts as an earlier post: same operator, same fingerprint, not the draft's own row; outcome *publishing*, or published / partially published / unconfirmed / rejected with `decided_at` inside the operator's Duplicate window. The most recent by decision time is named. Waiting, failed and skipped never count.
- [ ] `duplicates.spot` uses that rule. It still records every post and checks listened posts only. It no longer writes "waiting since".
- [ ] A draft that starts publishing, by press or automatically, takes the deal: its remembered post becomes *publishing* with the decision time now, in the transaction of `publishing.start`. The final outcome and time replace it at the end, as today.
- [ ] In `review._auto_publish`, for a listened draft, before a slot of the auto-publish limit is taken: under the operator's `users` row lock (`FOR NO KEY UPDATE`), look for a post that counts. Found → the draft is a Duplicate with the note and goes to review, no slot taken. Not found → it starts publishing under the same lock.
- [ ] The note for a post being published: "Same products as a post from *X*, being published now" (ticket 02 replaces it with the result).
- [ ] A hand forward is not checked at arrival or at publishing. A press is never checked.
- [ ] With the Duplicate window off, nothing is checked at either point.
- [ ] `duplicates.prune`: a decided post goes once its decision is older than `duplicate_memory_keep_seconds`; a waiting one once it is that old and its draft is gone.
- [ ] Tests (seam: webhook and fake listener, real Postgres; `tests/test_duplicates.py`):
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
