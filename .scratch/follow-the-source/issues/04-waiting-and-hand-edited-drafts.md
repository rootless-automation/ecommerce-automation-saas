# 04 — Source edits to waiting drafts, and hand edits win

**What to build:** A source edit to a draft still waiting replaces its content and redraws its review summary, and the draft keeps waiting. A hand edit, before or after publishing, blocks later source edits with a note.

**Blocked by:** 03.

**Status:** ready-for-agent

- [ ] Waiting draft: its forwarded, processed and publishable content and link results are replaced by the edit's; the master post is edited; the summary is redrawn with the new failed-link choices or none.
- [ ] It keeps waiting whatever the channel's approval mode, even if now clean. Its Duplicate mark and `review_note` are unchanged.
- [ ] An edit arriving while the draft is converting waits, then applies as above.
- [ ] Hand-edited (waiting, or published from a hand-edited draft): the source edit is not applied; a line under the master post says the source edited its post and the edit was not applied because the draft was edited by hand. Said once per post, not once per edit.
- [ ] Tests: waiting draft with a failed link, edit fixes it → summary has Publish now and Reject only, still waiting in an Auto channel; clean waiting draft, edit adds a failing link → retry choices appear; Publish now after an edit sends the edited version; hand edit then source edit → post unchanged, note; hand edit, publish, source edit → destinations unchanged, note; hand edit then source deletion → deleted (with 02).

## Comments

**2026-12-10 — Freebie links.** An edited post is sorted again as `.scratch/freebie-links/` ticket 04 decided (its "Source edit" item): left with only a Freebie link → not applied, note "Source edit not applied: it leaves only a Freebie link."; a new Freebie link beside products → not applied to what was published, note "Source edit not applied: it adds a Freebie link.", but applied to a draft still waiting, the link removed and its 🎁 summary line shown; a Freebie link the earlier version already had → applied, the link removed again. Test with `ProcessedPost.skip` (`Skip.ONLY_FREEBIE`) and `freebie_link`.
