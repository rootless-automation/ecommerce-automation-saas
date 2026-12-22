# 08 — A post its source deleted is forgotten for Duplicates

**What to build:** A source deletion gives the post's remembered-post row an outcome that does not count as an earlier post, so a corrected repost is a new post. Changes ADR-0008 as ADR-0009 says, on top of ADR-0011.

**Blocked by:** 02.

**Status:** ready-for-agent

- [ ] `duplicates.Outcome` gains `source_deleted`. It is not one of the decided outcomes (`_DECIDED`), so `spot`, `already_decided` and `renote` pass it over as they pass over `failed` and `skipped`.
- [ ] The row is found by the remembered post's ID kept on the followed post: `settle` works by draft ID, and a published post has no draft.
- [ ] A waiting draft dropped by a source deletion (ticket 02) gets this outcome, not `rejected`.
- [ ] After the outcome is committed, `duplicates.decided` queues `renote_duplicates`: the operator's other waiting drafts with the same products get the note of the next most recent decided post, or lose their note and Duplicate mark when there is none. A draft that was already shown keeps waiting for the operator either way.
- [ ] A post being published (`publishing`) is not touched until its publishing has finished (the deletion waits, ticket 02).
- [ ] A post the operator rejected is still remembered.
- [ ] `duplicates.prune` treats the outcome like any decided one (by `decided_at`).
- [ ] Tests: published, deleted by the source, reposted with the same products from an Auto channel → auto-publishes; rejected, then reposted → Duplicate; waiting draft deleted by the source, then reposted → not a Duplicate; A published, B's copy held as a Duplicate and published by the operator, A's source deletes → a third post is a Duplicate of B's; A published, B's copy waiting with the note, A's source deletes → B's note and mark are gone and its summary is redrawn; the duplicate window switched off → nothing is noted or removed.

## Comments

**2026-12-22 — Checked against the code.** Rewritten for ADR-0011 and ADR-0014, which changed `duplicates.py` after this was written:

- Only a decided post makes a Duplicate. The old third test ("channel B's earlier copy still counts") only holds when B's copy was itself decided; it is now two tests.
- Notes on other waiting drafts follow a decision (`renote_duplicates`), so a deletion has to queue it too.
- `remembered_posts.draft_id` is null once the draft is deleted, so the followed post keeps the remembered post's ID.
