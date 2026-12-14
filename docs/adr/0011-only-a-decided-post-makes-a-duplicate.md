---
Status: accepted (2026-12-14). To build: `.scratch/duplicates-decided/`. Changes ADR-0008's "Every outcome of the earlier post counts except failed", "Each copy starts the window again" and "The window runs from a post's arrival"; the rest of ADR-0008 stands.
---

# Only a decided post makes a Duplicate

ADR-0008 held a listened post as a **Duplicate** whenever another post with the same products had arrived within the **Duplicate window**, including one still waiting in the master channel. The operator reported what that does with mixed **approval modes**: a post from a *Manual* channel waits, ignored; the same deal then arrives from a channel on *Auto-publish when clean* and is held too, with "waiting since…", so the deal never goes out although the operator asked for that channel to publish by itself. From now on a post makes a later one a Duplicate only once it has been **decided**: published, partially published, possibly published (unconfirmed), rejected, or being published at that moment. A post that is only waiting blocks nothing, however long it has waited.

## Decisions

- **Waiting never blocks, with no grace period.** Setting a channel to *Auto-publish when clean* is the operator's standing word that its clean posts go out without a press. A draft from another channel that nobody has pressed is not a decision against the deal; Reject is.
- **Rejected still blocks.** It is the one explicit "no" the operator can give to a deal, and an auto-published copy can't be taken back.
- **A copy of a decided deal is still held, not dropped** (ADR-0008, unchanged): a draft in the master channel with the note, Publish now and Reject.
- **A deal is taken at the moment of publishing.** The check runs when a post's links have been processed, as before, and again at the instant a listened draft is about to auto-publish, under the per-operator lock that guards the **auto-publish limit**. A draft that starts publishing, by press or automatically, counts as decided from that instant. Of several copies heading for auto-publish, the first to finish converting clean publishes and the others are held; a draft that loses takes no slot of the limit.
- **The window runs from the decision**, not from the arrival: readers see a deal when it is published. A post published 29 hours after it arrived blocks copies for the whole window after that.
- **Only a decided copy starts the window again.** A held copy the operator ignores no longer extends it.
- **The note always means "this deal was decided".** A copy of a post that is only waiting carries no note. The note names the most recent decided post.
- **When a deal is decided, every other waiting draft of the operator with the same products gets the note** and keeps its buttons, whether it arrived before or after. A press on a draft with the note still publishes it: the note warns, it does not disable.
- **Notes say what happened, not what was started.** While the deciding post is being published the note says so; when the result is known it gives the outcome and time. If the publishing failed in every destination channel the post does not count (ADR-0008), so the note is removed.
- **A draft once shown for review stays in review.** A draft held because another copy was publishing is not auto-published when that publishing fails; it costs one press, or the next copy runs as a first one.
- **A post forwarded by hand is never held** (ADR-0008, unchanged), also at the moment of publishing: a **Re-forward** stays a deliberate repost. A hand forward that is waiting does get the note when its deal is decided elsewhere. The note informs; it does not make the draft a Duplicate.
- **Nothing is changed at rollout.** Drafts already held with "waiting since…" stay in review as they are. The rule applies to posts arriving after the deploy.

## Considered Options

- **Waiting blocks for a grace period** (say 30 minutes), to protect an operator about to press Reject: rejected. It brings back the reported problem for the length of the period and adds a timer to explain.
- **Waiting blocks only when the earlier post came from an Auto channel:** rejected. Such a post waits because of a failed link, the length limit or the auto-publish limit, none of which is a decision either.
- **Skip a copy of a published deal with a note, or drop it:** rejected again, for ADR-0008's reason: the same product at a new price has the same product key. Still the option to revisit if held copies become a burden.
- **Check only at arrival, counting a post on its way to auto-publish:** rejected. A press on a waiting draft while a copy is converting would still publish the deal twice, and a copy would stay held after the first one fell back to review.
- **Close the older waiting draft automatically** when a copy publishes: rejected. Newer copies keep their buttons, so the older one does too.
- **Leave the older waiting draft untouched:** rejected. It would be one unwarned press from publishing the deal twice.
- **Keep "waiting since…" as information only:** rejected. One note would then mean two things, and on a copy from an Auto channel it would describe a draft that has already published itself.
- **Auto-publish the held copy when the publishing it lost to fails:** rejected. Publishing that fails everywhere usually means the bot can't post in the destination channels, and the next one would fail too.
- **Release at rollout the copies held under the old rule:** rejected. It would publish hours-old deals at deploy time.

## Consequences

- An operator about to reject a waiting post can find the same deal auto-published from another channel a moment earlier. Accepted: that channel was set to do so.
- Two undecided copies of one deal look like two ordinary drafts. The operator learns they are the same deal when one of them is decided.
- A deal that keeps being copied but that the operator stops deciding on becomes free again one window after the last decision, and then auto-publishes from an Auto channel.
- A draft can become a Duplicate after its links were converted, when it loses at the moment of publishing. The conversion is spent on a post that then waits, as for any Duplicate.
- Remembered posts must be kept by their decision time, not their arrival: a post decided days after it arrived still blocks for a full window. A waiting post is kept for as long as its draft exists.
- No schema change: "being published" is one more value of the remembered post's outcome, and the decision time is already recorded.
