# 04 — Remove Freebie links from posts that have products

**What to build:** A post with a **Freebie link** is no longer always skipped. If it also has a product link or a **Page link** of an enabled merchant, its Freebie links are removed and it becomes a draft that waits for the operator. Only a post with nothing else worth converting is skipped, and every skip is told in the **Master channel**. See the **Freebie link** entry in `CONTEXT.md`.

**Blocked by:** 01 (done), 03 (done).

**Status:** done, except the Source edit item (waits for follow-the-source tickets 03 and 04, where it is noted)

## Why

Client feedback on ticket 01: posts often carry a deal and, beside it, the poster's own Freebie link. Skipping them throws the deal away. The client wants the deal kept, converted into the operator's affiliate link, without the Freebie link, and wants to see in the master channel what happened to every post with a Freebie link, skipped or not.

## Decisions (grilled 2026-12-10)

These replace ticket 01's "the whole post is skipped, including a post that also has product links", its operator chat reply, its silent listened skip, its listener filter, and its Source edit item.

- [x] **Case 2, the deal is kept:** after short links are expanded, the post has a Freebie link and at least one product link or Page link of an enabled merchant, or a short link of one that could not be expanded (it may lead to a product; added after review). A link that then fails to convert still counts: the case is decided by kind, not by outcome.
- [x] **Case 1, the post is skipped:** a Freebie link and nothing of the above: only **Other links**, links of a merchant that is not enabled, or no other link. Skipped whole as today: no link generator call, products not remembered.
- [x] **Album:** judged as one post, over every item. A product link in one caption and a Freebie link in another is case 2.
- [x] **Removal:** every Freebie link of a case 2 post is taken out as links to the source channel are (`content.remove`): a URL shown in the text is deleted with its spacing, a link behind text keeps its text, a button is dropped. The text around it is not guessed at.
- [x] **Never a Clean draft:** a case 2 draft waits for the operator in both **Approval modes**, as a Duplicate does: the leftover wording is only checked by a person.
- [x] **Review summary** of a case 2 draft: one line `🎁 Removed 1 Freebie link: check the text around it. Waits for you to publish.` (`2 Freebie links: check the text around them.` …). Freebie links are not listed as the merchant's links. No reply in the operator chat.
- [x] **Duplicates:** a case 2 post is like any other: its products are remembered and compared; the Freebie link plays no part. Both notes show when both apply.
- [x] **Case 1 message**, in the **Master channel**, for every skipped post however it arrived, no buttons, never the Freebie link itself:
  - listened: `🎁 Skipped a post from <listened channel title>: it has only a Freebie link.`
  - by hand: `🎁 Skipped a post you forwarded: it has only a Freebie link.`
  - followed by a link to the source post when the source channel is public (`https://t.me/<username>/<message id>`).
- [x] **Operator chat reply** `Skipped: this post has a Freebie link.` is gone.
- [x] **No usable master channel:** the case 1 message is dropped with a log line, never held. It takes the master channel's turn like a preview does.
- [x] **Listener:** the filter that kept posts with a Freebie link in sight from the bot is gone. Such a post is forwarded like any with an enabled merchant's link (a Freebie link is one); the bot decides the case.
- [x] **Unchanged:** hand-edited drafts, a short link that can't be expanded (not taken for a Freebie link), a late album part, a fixed rule with no setting and no schema change.
- [ ] **Source edit** (for follow-the-source tickets 03 and 04, not built here). The edited post is sorted again:
  - case 1 after the edit: not applied, note `Source edit not applied: it leaves only a Freebie link.`
  - case 2, and the Freebie link is new: not applied to what was published, note `Source edit not applied: it adds a Freebie link.`; to a draft still waiting it is applied, the Freebie link removed and the 🎁 line shown.
  - case 2, and the earlier version already had a Freebie link: applied, the Freebie link removed again.

## Tests

Seam: webhook and fake listener, real Postgres, as in `tests/test_freebie_links.py`.

- [x] Hand forward with only a Freebie link → no draft, the "you forwarded" message in the master channel, nothing in the operator chat.
- [x] Listened post with only a Freebie link in sight → forwarded, no draft, the message naming the channel with a link to the post; the listener's copy deleted.
- [x] Freebie link with only an Other link → case 1.
- [x] Hand forward with a product link and a Freebie link → a draft, the Freebie URL gone from the preview, the product converted, the 🎁 line, Publish now and Reject.
- [x] Freebie link behind text → the text kept without its link; as a button → the button dropped.
- [x] Short link leading to a Freebie link, beside a product link, from an auto-publish channel → case 2, the short link removed, not published. A Page link beside a Freebie link → case 2 (`tests/test_page_links.py`).
- [x] Album with a product in one caption and a Freebie link in another → one draft, case 2.
- [x] Case 2 post, then the same product alone from another listened channel → a Duplicate.
- [x] No usable master channel → case 1 message dropped, no held draft.

## Comments

**2026-12-10 (implemented, branch `feature/safeguard-before-link-generation`):**

- **Sorting:** `pipeline.process` takes a post's Freebie links out with the links to the source channel (`content.remove`) and keeps them as `LinkStatus.FREEBIE` results, stored with the draft. `ProcessedPost.skipped_for_freebie_link` (a Freebie link and no `is_product` link: pending product or Page link of an enabled merchant) is the skip; `process_links` returns the Freebie link only then.
- **Case 2:** `drafts.has_removed_freebie_links` keeps `_auto_publish` from treating the draft as clean. `link_summary` leaves Freebie links out of the merchant's count and adds the 🎁 line.
- **Case 1:** `review._skip_for_freebie_link` sends the note in the master channel in its turn (`take_turn`, key `<draft>:skipped`), before deleting the draft; with no usable master channel it logs and drops it; a channel that refuses because the bot can't post there is recorded so. The listened channel's title names the source, and `SourceChannel` now keeps the post's `message_id` (from `forward_origin`) for the public link. No schema change: it is in the draft's JSON.
- **Gone:** the operator chat reply and its plumbing (`forwarded_message_id` on `send_preview`, `reply_to` on `send_message`), and the listener's Freebie filter.
- **Tests:** `tests/test_freebie_links.py` (15), `tests/test_page_links.py` (the Page link beside a Freebie link now kept). Full suite 526 passed; mypy and ruff clean.
- **Burst** (`pytest -m burst -s`): the campaign burst 150 posts in 64.7 s (as before). The mixed burst, now with one post in ten carrying only a Freebie link: 150 posts in 60.8 s (53 s before: every post is now forwarded, and each skip is a note in the master channel); 30 held with a Freebie link removed, 15 skipped with a note, 15 Page link posts and 24 products published, 66 Duplicates held; no 429, no failed job.

**2026-12-10 — review follow-ups.** Two reviews (standards, spec) and the burst on `ecad320`: no blocking findings. Done after:
- A Daraz short link that could not be expanded, beside a Freebie link, makes the post case 2, not case 1 (`LinkResult.may_hide_a_product`), as ticket 01 never skipped a post on suspicion.
- "check the text around them" for two or more.
- `ProcessedPost.only_freebie` renamed `skipped_for_freebie_link`; `review._review_chat` and `review._master_channel_refused` replace three copies of the same checks.
- Tests added: the skipped hand forward leaves no draft row; a hand forward from a public channel gets the link to its post; a Duplicate that also had a Freebie link removed shows both notes; the unexpandable short link above.
