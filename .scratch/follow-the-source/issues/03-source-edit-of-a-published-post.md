# 03 — A source edit changes the published post everywhere

**What to build:** When a source edits a followed single post that is already published, the edit is converted again and, if clean, applied in place in the master channel and every destination channel, in both approval modes. Otherwise nothing changes and a note says why.

**Blocked by:** 02.

**Status:** ready-for-agent

## The edit reaches the bot

- [ ] Schema, on the `migration` branch (additive): the `followed_post_edits` table as in the spec ("An edit waits in the line of forwards").
- [ ] `Client.listen` gains a callback for edited posts, with the post's edit time; the fake listener gains editing a post. The runtime matches an edit to the operator's followed post by source chat and message ID. It is not filtered on having a merchant link, nor skipped because a merchant connection is expired.
- [ ] An edit no newer than the edit time last applied is ignored. Otherwise its row is written (a newer edit of the same message replaces an older one) and the line is worked.
- [ ] `ForwardLine` sends waiting edits with waiting pickups, oldest first, with the same gap and FloodWait rules, forwarded or as a Copy by the channel's mark at that moment. An edit is not given up after the catch-up window; it waits as long as its post is followed.
- [ ] The webhook: `match_forward` and `match_copy` look for a pickup first, then for a waiting edit of the operator's (a forward by the origin on the followed post, a copy by the marker's token, sent within `listener_pickup_match_seconds`). A match stores the content on the edit row and queues the conversion. It never makes a draft. A redelivered update changes nothing.
- [ ] The listener's forward or copy is deleted from its chat with the bot, as a pickup's is.
- [ ] An edit of a post whose pickup is still waiting in the line needs nothing: the pickup sends the current version.

## Converting and applying

- [ ] The edited post goes through `links/pipeline.process` and the merchant conversion as they are when the edit arrives: links converted with the operator's cache and connections, Social links, Freebie links and links to the source channel taken out. Text to strip and the footer are not built yet; an edit takes them when they are.
- [ ] The conversion works without a draft: `links/conversion.py` converts links that have no `link_results` rows, with the cache, the pacer and the expiry handling unchanged. No draft is created.
- [ ] Clean (no failed links, within the length limit, something left to publish): text or caption edited everywhere it was sent; a replaced photo or video replaced (`editMessageMedia`, new in the client). Whether the media changed is told by the bot's `file_unique_id` on the record (`telegram/media.py` keeps only `file_id` today).
- [ ] A note in the master channel, sent as a reply to the post (replying is new in the client), says the source edited it.
- [ ] Not clean: nothing published changes; the note says the source's edit was not applied and why: a failed link, too long, or "nothing is left once its links are removed" (`Skip.NOTHING_LEFT`).
- [ ] An edit that removes every merchant link is clean and applied, as long as text or media is left.
- [ ] Protected channels: while the channel's posts are copied, the edit is sent as a Copy; one that changes only the text sends the text alone. If its posts are not copied when the edit comes, or the copy can't be made (`CannotCopy`), nothing changes and the note says why.
- [ ] Of several edits not yet applied, only the latest is; the source's edit time last applied is recorded.
- [ ] An applied edit that changes the post's products replaces its remembered post's fingerprint (ticket 08).
- [ ] The bot's own edit of the master post is not taken for a hand edit by `review.handle_edit`.
- [ ] Jobs: conversion on the `conversion` queue, applying on the `publishing` queue, each edit taking a turn from its channel's limiter. A message already as it should be counts as done.
- [ ] Edits take no slot of the auto-publish limit. Duplicate status is untouched.

## Tests

- [ ] Price changed → every channel and the master post edited with the operator's link, in a Manual and in an Auto channel. Once with a Daraz link, once with a Cartup link (`fake_affise.py`).
- [ ] New link fails → no edits, note. Merchant connection expired → no edits, note.
- [ ] Too long → no edits, note.
- [ ] "Sold out" without links → applied. Only a WhatsApp line left → not applied, note.
- [ ] Photo replaced → media edited. Text changed, photo the same → caption edited, no media call.
- [ ] Two quick edits → the latest only. An edit older than the one applied → ignored.
- [ ] A channel the operator removed → skipped; a failed delivery's channel → skipped; an `unknown` delivery's channel → skipped.
- [ ] Edit of a post never picked up, with a merchant link added → ignored, and no draft is made of the re-forward.
- [ ] The operator's own account is the listener and forwards the same post by hand → a new draft, not an edit.
- [ ] Protected channel, copied: text edit → text alone sent, media kept; copy too large → not applied, note; copying switched off → not applied, note.
- [ ] FloodWait while the edit is in the line → sent after it, applied once.
- [ ] Auto-published post shown by `auto_result` → edited in the master channel too.

## Comments

**2026-12-10 — Freebie links.** An edited post is sorted again as `.scratch/freebie-links/` ticket 04 decided (its "Source edit" item): left with only a Freebie link → not applied, note "Source edit not applied: it leaves only a Freebie link."; a new Freebie link beside products → not applied to what was published, note "Source edit not applied: it adds a Freebie link.", but applied to a draft still waiting, the link removed and its 🎁 summary line shown; a Freebie link the earlier version already had → applied, the link removed again. Test with `ProcessedPost.skip` (`Skip.ONLY_FREEBIE`) and `freebie_link`.

**2026-12-22 — Checked against the code.** Changed since 2026-12-06:

- How an edit reaches the bot is now spelled out. "Marked so the webhook routes it" could not be built on today's listener: the line of forwards is the `listener_pickups` rows, unique per message, and a second forward of a matched post is taken for one made by hand.
- "Text to strip, footer" are not in the code. Named as not built.
- An edit that leaves nothing (`Skip.NOTHING_LEFT`, from the Social-links work) is not applied. User story 10 holds while text or media is left.
- Conversion without a draft is called out: `Converter.convert` works on a draft's `link_results`.
- Protected-channel cases added to the ticket; they were in the spec only.
- Cartup is the second merchant since 2026-12-16. Nothing here depended on Daraz; one test uses a Cartup link.
- The fingerprint of the remembered post follows an applied edit (ADR-0011, ADR-0014 changed what is compared).
