# 04 — Source edits to waiting drafts, and hand edits win

**What to build:** A source edit to a draft still waiting replaces its content and redraws its review summary, and the draft keeps waiting. A hand edit, before or after publishing, blocks later source edits with a note.

**Blocked by:** 03.

**Status:** ready-for-agent

- [ ] Waiting draft (ready): its forwarded, processed and publishable content and link results are replaced by the edit's; the master post is edited; the summary is redrawn with the new failed-link choices or none. The draft's content is updated before the post is edited, so the bot's own edit is not taken for a hand edit.
- [ ] It keeps waiting whatever the channel's approval mode, even if now clean. Its Duplicate mark and the duplicate line of its `review_note` are unchanged by the edit.
- [ ] Its remembered post's fingerprint is replaced by the edited post's, or the row removed when no product, page or shop is left. `renote_duplicates` goes on working by the new fingerprint.
- [ ] An edit arriving while the draft is collecting or converting comes back when that is done, then applies as above.
- [ ] Held draft: its content and link results are replaced; nothing is shown, so nothing is redrawn. It is posted with the edited content when the master channel works.
- [ ] An edit that is not clean still replaces a waiting draft's content: the operator sees it with its failed-link choices. Only what leaves nothing to publish (`Skip.NOTHING_LEFT`, or only a Freebie link) is not applied, with a line in `review_note` saying why.
- [ ] Hand-edited (waiting, or published from a hand-edited draft): the source edit is not applied, and nothing is sent to the bot for it. A note says the source edited its post and the edit was not applied because the draft was edited by hand: a line in `review_note` for a waiting draft, a reply to the post for a published one. Said once per post, not once per edit.
- [ ] Tests: waiting draft with a failed link, edit fixes it → summary has Publish now and Reject only, still waiting in an Auto channel; clean waiting draft, edit adds a failing link → retry choices appear; Publish now after an edit sends the edited version; edit changes the product → a later post with the new product is a Duplicate once this one is published, one with the old product is not; held draft edited, then the master channel is set → the edited version is posted; hand edit then source edit → post unchanged, note; a second source edit → no second note; hand edit, publish, source edit → destinations unchanged, note; hand edit then source deletion → deleted (with 02).

## Comments

**2026-12-10 — Freebie links.** An edited post is sorted again as `.scratch/freebie-links/` ticket 04 decided (its "Source edit" item): left with only a Freebie link → not applied, note "Source edit not applied: it leaves only a Freebie link."; a new Freebie link beside products → not applied to what was published, note "Source edit not applied: it adds a Freebie link.", but applied to a draft still waiting, the link removed and its 🎁 summary line shown; a Freebie link the earlier version already had → applied, the link removed again. Test with `ProcessedPost.skip` (`Skip.ONLY_FREEBIE`) and `freebie_link`.

**2026-12-22 — Checked against the code.** Added since 2026-12-06: held drafts, the remembered post's fingerprint following the edit, edits that leave nothing to publish, and where the notes go (`review_note` for a waiting draft, a reply for a published one). `renote_duplicates` (ADR-0011) can rewrite the duplicate line of `review_note` at any time; "unchanged" here means the edit itself does not touch it.
