# 09 — Live check and user manual

**What to build:** The feature is checked against real Telegram, and the user manual, model docs and diagrams explain it.

**Blocked by:** 01–08.

**Status:** ready-for-human

- [ ] `docs/user-manual.md`: what happens when a source edits or deletes a post, the 48 hours, the deletion record, why a hand edit stops source edits, the switch, the admin rights the bot needs in destination channels, and what an edit in a protected channel needs (*Copy protected posts*).
- [ ] `docs/models/`: the `followed_posts` and `followed_post_edits` tables; the changed `listened-channel`, `remembered-post` and `draft` pages.
- [ ] `docs/diagrams/`: a sequence for a source edit and one for a source deletion; the two tables in `er-diagram.md`; the new job types in the table of `sequence-background-jobs.md`; the line of forwards in `sequence-listening.md`; the index.
- [ ] `CONTEXT.md` and ADR-0009: brought in line with what was built, and ADR-0009's "To verify" answered (ticket 01).
- [ ] Live: source edits a published post's price → master and every destination change. Source deletes it → gone everywhere, record in the master channel. Once with a Daraz post, once with a Cartup post.
- [ ] Live: waiting draft edited by the source; hand-edited draft then source edit; album caption, replaced photo, deleted item.
- [ ] Live: a protected channel with *Copy protected posts* on: text edit, replaced photo, deletion.
- [ ] Live: redeploy, delete a source post meanwhile → removed after the restart.
- [ ] Live: switch off → nothing follows.
- [ ] Live: a corrected repost after a source deletion → published as a new post, not held as a Duplicate.

## Comments

**2026-12-22 — Checked against the code.** Blocked by 01 as well: the live check can't pass with its questions open. Added the protected-channel and Cartup checks, the repost check, and the diagram files that exist now (`docs/diagrams/` was brought up to date on 2026-12-22).
