# 05 — Album changes are mirrored item by item

**What to build:** For a followed album, a caption edit, a replaced item and a deleted item are mirrored by position, in the master channel and every destination channel.

**Blocked by:** 03, and 01 for replacing media.

**Status:** ready-for-agent

- [ ] The followed-post record keeps the album's message IDs in order, at the source and everywhere it was sent, and which items remain.
- [ ] An edited item is sent to the bot alone (one `followed_post_edits` row per source message), so no album is assembled again. Its place in the album is found by its source message ID.
- [ ] Caption edit: converted and applied to the item that carries the caption, by the rules of 03 and 04.
- [ ] Item replaced: the same position is replaced everywhere.
- [ ] Item deleted: the same position is deleted everywhere. If it carried the caption, the caption is put on the first remaining item.
- [ ] Every item deleted, together or one after another: a source deletion (02), with one deletion record.
- [ ] A waiting album draft follows the same changes and publishes what remains.
- [ ] Protected channels: one item of a copied album is copied alone, by the rules of 03.
- [ ] Tests: caption edited; second photo replaced; second of three deleted; first (captioned) of three deleted → caption on the next; all deleted one by one → record once; waiting album loses an item, then Publish now → two items sent; two items edited at once → both applied; one item of a copied album replaced.

## Comments

**2026-12-22 — Checked against the code.** An edited item goes to the bot alone, by its own row in the line. Sending the whole album again would need the album assembly of new posts (`albums.py`) for something that is not a new draft.
