# 02 — A decision puts the note on the other waiting copies

**What to build:** When a deal is decided, every other waiting draft of the operator with the same products gets the note, and keeps its buttons. The note gives the result once it is known, and is removed when the publishing it refers to failed in every channel. See `../spec.md` (stories 15–23) and ADR-0011.

**Blocked by:** 01.

**Status:** done

- [x] Whenever a remembered post changes outcome (starts publishing, finishes publishing, is rejected), look again at the operator's other remembered posts with the same fingerprint that are waiting and whose draft still exists.
- [x] Each such draft gets the note for the most recent post that counts for it (ticket 01's rule), or loses its Duplicate note when none counts. A listened draft is marked or unmarked as a Duplicate with it; a hand forward gets the note only and is never marked.
- [x] A draft already shown for review has its review summary redrawn (`review.redraw_summary_job`), buttons unchanged. A draft still converting, or held for a missing master channel, shows the note when it is first posted.
- [x] Another note on the draft ("Auto-publish limit reached…") is kept when the Duplicate note is added, replaced or removed. `review_note` is one string of 255 characters today: fit both, or say in a comment here what was done instead.
- [x] "being published now" becomes "published at 10:05" (or "published to some channels at", "possibly published at") when the result is known.
- [x] After a publishing that failed everywhere, a draft that was held for it stays in review: its note goes, nothing is auto-published.
- [x] A press on Publish now on a draft with the note publishes it.
- [x] Drafts held before the deploy with "waiting since…" are not searched for or changed on their own; they are treated like any waiting draft the next time their deal is decided.
- [x] Tests (same seam):
  - the reported case, continued: after the c-2 copy auto-publishes, the waiting c-1 draft's summary starts with "Same products as a post from c-2, published at …" and still has both buttons; pressing Publish now publishes it;
  - one of two waiting copies is published by press → the other gets the note; rejected → the other gets "rejected at";
  - a waiting hand forward gets the note and is not marked a Duplicate;
  - the loser of the race in ticket 01 first reads "being published now", then the result;
  - the publishing fails in every channel → the note is removed from the loser and from an older waiting draft; neither is published; the next copy to arrive auto-publishes;
  - published earlier, then a second publishing of the same deal fails → the waiting draft's note names the earlier published post;
  - a draft with the auto-publish limit's note keeps it through all of the above;
  - a draft still converting when its deal is decided is shown with the note, and from an Auto channel is held.

## Comments

**2026-12-14 (implemented with ticket 01, same branch):**

- **A job, not inline** (`renote_duplicates`, `app/duplicates.py` `renote_job`; queued by `duplicates.decided`): the first version updated the notes inside the press handler and hung in tests, because a draft is row-locked for as long as a Telegram call about it takes. The job takes each waiting draft's lock in turn and never the operator's, so it can't deadlock with the checks, which take them in the other order.
- **When it is queued:** after the commit of `take` (press and auto-publish), of the publisher's `finish`, and of a Reject; only if another post of the deal is still waiting with a draft, which the same UPDATE that records the outcome reports. A post with no copies queues nothing: the round-trip budget (`tests/test_round_trips.py`) is unchanged.
- **What it does:** for each waiting draft of the deal (converting, held or ready), the note of the most recent post that counts, or no Duplicate note when none does; `drafts.duplicate` follows for a listened draft and is never set for a hand forward. A summary already shown is redrawn through `redraw_summary`, which until now only redrew hand-edited drafts and now redraws any ready one from its link results.
- **Two notes in one field:** `review_note` holds the Duplicate line first and the auto-publish limit's line under it, separated by a newline (at most about 195 + 35 characters of 255). The Duplicate line is recognised by its start, "Same products as ".
- **Not done:** a draft released from HELD keeps the note it had; nothing re-checks it on release beyond the check at auto-publishing. A hand forward that arrives after its deal was decided gets no note (it is a Re-forward); only one already waiting does.
- Tests: in `tests/test_duplicates.py`, with ticket 01's.
