---
Status: accepted (2026-12-06). To build: `.scratch/duplicates/`. Changes ADR-0001's "no duplicate-content or product-key check runs across drafts" for posts picked up from listened channels. Changed by ADR-0011 (2026-12-14): a waiting earlier post no longer counts, the window runs from the decision, and only a decided copy starts it again. Changed by ADR-0014 (2026-12-21): a post with no product is compared on its pages and shops.
---

# A listened post with the same products as a recent one is held for review

Source channels copy each other, and some repeat their own posts, so with several listened channels the same deal reaches the operator's readers more than once. Until now nothing compared one draft with another (ADR-0001), which was right while every post was chosen by hand. From now on a post picked up from a **listened channel** is a **Duplicate** when its set of **product keys** equals that of another post of the same operator that arrived within the **Duplicate window** (24 hours by default). A Duplicate is still posted in the master channel as a draft, but it is not a **clean draft**: it never auto-publishes, and its review summary says which earlier post it matches and what happened to that one.

## Decisions

- **Same products, not same text or same origin.** Channels rewrite the text and swap in their own affiliate link; the product key, taken after tracking parameters are stripped, is what stays the same.
- **The sets must be equal**, ignoring order and a product linked twice. Only product keys of the operator's enabled merchants count. A single-deal post after a roundup that contained it is not a Duplicate.
- **Only listened posts are checked.** A post forwarded by hand was chosen by the operator and is never a Duplicate (a **Re-forward** stays a deliberate repost). It is remembered, so a later pickup of the same products is a Duplicate of it.
- **Held, not dropped.** The operator publishes or rejects it like any draft that fell back to Manual. Nothing is published twice without a press, and nothing disappears.
- **Every outcome of the earlier post counts except failed**: waiting, published, partially published, unconfirmed and rejected. After a failure no reader saw the deal, so the next copy runs as a first one.
- **The first post whose links finish processing is the original**; of two arriving together, exactly one is.
- **Each copy starts the window again**, and the note names the most recent earlier post that counts. The window runs from a post's arrival, not from its publishing.
- **No product keys, no check.** A post whose merchant links name no product is neither checked nor remembered. A post with some unresolved links is compared on the keys it has.
- **Pages are not products** (added 2026-12-09, with **Page links**, `.scratch/freebie-links/` ticket 03). A Page link has a product key so that its affiliate link can be cached, but it does not count here: channels post the same campaign page with different deals. A post with only Page links is neither checked nor remembered, and a product posted with a Page link is compared on the product alone.
- **Shops are not products either** (added 2026-12-11, with **Shop links**, `.scratch/shop-links/` ticket 01). A Shop link has a product key for the same reason and is left out the same way: channels post the same shop with different deals.
- **The window is an operator setting** in Publishing settings, and can be switched off.

## Considered Options

- **Drop a duplicate, or skip it with a note** (the original brief, §5.2, dropped it): rejected. The same product at a new price the next day has the same product key; dropping would lose a real deal, and a skipped post could only be published by finding and forwarding it by hand.
- **Match on a content hash or on the forward's origin**: rejected. Both miss a copy with one changed emoji or a different affiliate link, which is most copies.
- **Subset or overlap matching**: rejected for now. It is harder to explain in a one-line note, needs a comparison against every recent post instead of one lookup, and behaves the same as exact matching for single-product posts, the common shape.
- **Check hand forwards too**: rejected. It would contradict the Re-forward rule the operator relies on.
- **A rejected earlier post does not count**: rejected. Holding costs one press; an auto-published copy of a deal the operator turned down can't be taken back.
- **The window runs only from the original**: rejected. A deal still being copied around is still the same deal.
- **A separate rule, "a Duplicate never auto-publishes"**: rejected in favour of making it part of **clean draft**, so one rule decides auto-publishing.

## Consequences

- Drafts and their link results are deleted when they finish, so the products of recent posts need their own record per operator (a new table, pruned once past the longest window).
- A product that a channel reposts more often than the window auto-publishes once and is held every time after. The operator publishes it by hand when they want it again, or shortens the window.
- A channel can avoid the check by adding or removing one product. That post goes through as every post did before this decision.
- A short link that fails to expand changes the set: a post can be held as a Duplicate of one with fewer products, or a real Duplicate can pass. The first costs one press; the second is the old behaviour.
- With many listened channels carrying one deal, the master channel shows one normal draft and one held draft per copy. If that becomes a burden, skipping with a note is the option to revisit.
