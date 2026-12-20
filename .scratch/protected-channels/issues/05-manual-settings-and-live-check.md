# 05 — User manual, deployment settings, and the live check

**What to build:** The docs say what the system now does, and the two assumptions of ADR-0013 are checked against Telegram.

**Blocked by:** 02, 03, 04.

**Status:** ready-for-human (the docs are done; the live check is left)

## Decisions

- [x] `docs/user-manual.md`: B3's line on hand forwards from a protected channel points to listening with *Copy protected posts*; B7 describes the *Protected* mark, the switch, what a Copy keeps and what is skipped; the troubleshooting line no longer says such a channel can't be listened to; the system owner's part names `LISTENER_COPY_PROTECTED`.
- [x] `render.yaml` and `backend/.env.example` carry `LISTENER_COPY_PROTECTED`.
- [x] `.scratch/follow-the-source/spec.md`: an edited post goes to the bot through the same seam; a text-only edit of a copied post sends the text alone.
- [x] Model docs, if `docs/` describes `listened_channels` and `listener_pickups`.

## Live check (needs a spare Telegram account and a protected test channel: ready-for-human)

- [ ] A text post, a photo post with a URL button and an album each produce a matching draft.
- [ ] **Album assumption:** every album item's update carries `reply_to_message`. If not: token in each item's caption (ADR-0013, "To verify").
- [ ] A video over 50 MB produces a skip note.
- [ ] Turning protection on stops pickups with one alert; turning it off resumes forwarding.
- [ ] **Media by reference:** whether sending a protected post's media without downloading is refused.
