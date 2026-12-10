# 03 — A source edit changes the published post everywhere

**What to build:** When a source edits a followed single post that is already published, the edit is converted again and, if clean, applied in place in the master channel and every destination channel, in both approval modes. Otherwise nothing changes and a note says why.

**Blocked by:** 02.

**Status:** ready-for-agent

- [ ] The listener hears edits of followed posts and forwards the edited post to the bot again, marked so the webhook routes it to the followed post and never makes a second draft.
- [ ] The edited post goes through the link pipeline (conversion, text to strip, footer) with the operator's current publishing settings.
- [ ] Clean (no failed links, within the length limit): text or caption edited everywhere it was sent; a replaced photo or video replaced (`editMessageMedia`, new in the client). A line under the master post says the source edited it.
- [ ] Not clean: nothing published changes; a note under the master post says the source's edit was not applied and why.
- [ ] An edit that removes every merchant link is clean and applied.
- [ ] Of several edits not yet applied, only the latest is; the source's edit time last applied is recorded.
- [ ] The bot's own edit of the master post is not taken for a hand edit by `review.handle_edit`.
- [ ] Edits take no slot of the auto-publish limit. Duplicate status is untouched.
- [ ] Tests: price changed → every channel and the master post edited with the operator's link, in a Manual and in an Auto channel; new link fails → no edits, note; too long → no edits, note; "Sold out" without links → applied; photo replaced → media edited; two quick edits → the latest only; a channel the operator removed → skipped; a failed delivery's channel → skipped; edit of a post never picked up, with a merchant link added → ignored.

## Comments

**2026-12-10 — Freebie links.** An edited post is sorted again as `.scratch/freebie-links/` ticket 04 decided (its "Source edit" item): left with only a Freebie link → not applied, note "Source edit not applied: it leaves only a Freebie link."; a new Freebie link beside products → not applied to what was published, note "Source edit not applied: it adds a Freebie link.", but applied to a draft still waiting, the link removed and its 🎁 summary line shown; a Freebie link the earlier version already had → applied, the link removed again. Test with `ProcessedPost.skip` (`Skip.ONLY_FREEBIE`) and `freebie_link`.
