# 03 — User manual and a live check

**What to build:** The user manual describes the new rule, and the reported case is run once against real Telegram. See `../spec.md` and ADR-0011.

**Blocked by:** 01, 02.

**Status:** ready-for-human

- [x] `docs/user-manual.md`, "Duplicates" and the Duplicate window row of the settings table: a copy is held only when its deal was published or rejected within the window; a waiting post blocks nothing; the window counts from the decision; other waiting copies get the note when a deal is decided. Say plainly that a deal waiting from a Manual channel can go out from an Auto channel first.
- [x] `docs/models/draft.md` and `docs/models/publishing-settings.md`, where they describe the Duplicate mark, the note and the window.
- [ ] Live check with three listened channels: c-1 on Manual, post a product and leave the draft; set c-2 to Auto and post the same product → it publishes and the c-1 draft gets the note; post it again from c-3 and c-1 → both are held with the note; press Publish now on one → it publishes.
- [ ] Tell the client what changes for drafts already waiting at the deploy: nothing, they stay in review.

## Comments

**2026-12-14 (documentation done, branch `feature/duplicates-of-decided-posts-only`):**

- `docs/user-manual.md`: the feature table row, the Duplicate window row, the "Duplicates" section and the troubleshooting row now describe ADR-0011. The bullet on which products match was left as it is: the Shop links work on `development` changes it.
- `docs/models/`: `draft.md`, `publishing-settings.md` and `remembered-post.md` (the `publishing` outcome, `decided_at` as the window's start, the new reads and the note job, the locks).
- **Left for a human:** the live check against real Telegram, and telling the client. Status stays `ready-for-human` until both are done.
