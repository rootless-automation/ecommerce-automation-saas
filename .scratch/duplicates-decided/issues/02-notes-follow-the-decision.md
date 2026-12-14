# 02 — A decision puts the note on the other waiting copies

**What to build:** When a deal is decided, every other waiting draft of the operator with the same products gets the note, and keeps its buttons. The note gives the result once it is known, and is removed when the publishing it refers to failed in every channel. See `../spec.md` (stories 15–23) and ADR-0011.

**Blocked by:** 01.

**Status:** ready-for-agent

- [ ] Whenever a remembered post changes outcome (starts publishing, finishes publishing, is rejected), look again at the operator's other remembered posts with the same fingerprint that are waiting and whose draft still exists.
- [ ] Each such draft gets the note for the most recent post that counts for it (ticket 01's rule), or loses its Duplicate note when none counts. A listened draft is marked or unmarked as a Duplicate with it; a hand forward gets the note only and is never marked.
- [ ] A draft already shown for review has its review summary redrawn (`review.redraw_summary_job`), buttons unchanged. A draft still converting, or held for a missing master channel, shows the note when it is first posted.
- [ ] Another note on the draft ("Auto-publish limit reached…") is kept when the Duplicate note is added, replaced or removed. `review_note` is one string of 255 characters today: fit both, or say in a comment here what was done instead.
- [ ] "being published now" becomes "published at 10:05" (or "published to some channels at", "possibly published at") when the result is known.
- [ ] After a publishing that failed everywhere, a draft that was held for it stays in review: its note goes, nothing is auto-published.
- [ ] A press on Publish now on a draft with the note publishes it.
- [ ] Drafts held before the deploy with "waiting since…" are not searched for or changed on their own; they are treated like any waiting draft the next time their deal is decided.
- [ ] Tests (same seam):
  - the reported case, continued: after the c-2 copy auto-publishes, the waiting c-1 draft's summary starts with "Same products as a post from c-2, published at …" and still has both buttons; pressing Publish now publishes it;
  - one of two waiting copies is published by press → the other gets the note; rejected → the other gets "rejected at";
  - a waiting hand forward gets the note and is not marked a Duplicate;
  - the loser of the race in ticket 01 first reads "being published now", then the result;
  - the publishing fails in every channel → the note is removed from the loser and from an older waiting draft; neither is published; the next copy to arrive auto-publishes;
  - published earlier, then a second publishing of the same deal fails → the waiting draft's note names the earlier published post;
  - a draft with the auto-publish limit's note keeps it through all of the above;
  - a draft still converting when its deal is decided is shown with the note, and from an Auto channel is held.
