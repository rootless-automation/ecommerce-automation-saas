---
Status: accepted (2026-12-21). Changes ADR-0008's "Pages are not products" and "Shops are not products either" for a post that has no product; the rest of ADR-0008 and ADR-0011 stands.
---

# A post with no product is compared on its pages and shops

ADR-0008 left **Page links** and **Shop links** out of the **Duplicate** check, because channels post the same campaign page or shop with different deals. A post with only such links was therefore neither checked nor remembered. On 2026-12-21 an operator reported the result: a listened post with three Cartup campaign pages was auto-published at 00:38 and again, with the same title and the same links, at 00:55 (`docs/research/cartup-duplicate-post.md`). The rule was the same for Daraz. The operator's requirement is that a duplicate is held whatever kinds of link the post has.

## Decisions

- **A post with a product is compared on its products alone**, as before. A page or shop beside a product still adds nothing, so a product posted with a campaign page is a Duplicate of the same product posted alone.
- **A post with no product is compared on its set of pages and shops.** The sets must be equal, ignoring order and repeats, like product sets. Such a post is now remembered, so it also starts the **Duplicate window** and takes the note.
- **One rule for every merchant.** It reads product keys only, so it holds for Daraz and Cartup and for any merchant added later.
- **A post with no product, page or shop is still not checked**: there is nothing to compare it on.
- **The note keeps its wording**, "Same products as …", for a post of pages and shops too.

## Considered Options

- **Compare every post on all its keys together** (products, pages and shops): rejected. The same product with a different campaign page beside it would stop being a Duplicate, which ADR-0008 holds today.
- **Compare a post of pages and shops on its text as well**: rejected. Channels reword what they copy, which is why ADR-0008 does not match on text; a held post costs one press.
- **Leave it, and have operators set such channels to Manual**: rejected. The operator asked for duplicates to be held in every case.

## Consequences

- A channel that posts the same campaign page with different deals written in the text, and no product link, auto-publishes the first such post and has the later ones held for the length of the window. The operator publishes them with one press.
- No schema change: the fingerprint of a remembered post is computed from other keys, in the same column.
- A post with a product and a page is not a Duplicate of a post with that page alone, nor the other way round.
