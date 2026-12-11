# 01 — Skip every post that has a Freebie link

**What to build:** A post with a link the system recognises as a **Freebie link** is skipped whole: no draft, nothing in the master channel, nothing published. See the **Freebie link** entry in `CONTEXT.md`.

**Blocked by:** nothing.

**Status:** done, except the Source edit decision (waits for follow-the-source)

## Why

A Freebie link asks readers to help one person complete a Daraz freebie task; it carries that person's referral (`ownerId`, `taskId`, `laz_share_info=…_referral`). Today such a link never reaches the link generator, but it is not stopped either: `pages.daraz.com.bd` is not a host the Daraz adapter matches, so the link is an **Other link**, kept in the draft as it is, and the draft can auto-publish. Arriving as an `s.daraz.com.bd` short link, it also gets the post picked up from a listened channel.

## What a Freebie link is

Host `pages.daraz.com.bd` and a `wh_pid` query parameter whose (decoded) path ends in `/slash/slash-share`. Nothing else is looked at: the referral parameters also appear on pages that are not Freebie links.

Freebie links (all four samples from the operator have this shape):

```
https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?hybrid=1&…&wh_pid=%2Flazada%2Fchannel%2Fbd%2Fslash%2Fslash-share&taskId=54632759&ownerId=700555110010&dsource=share&laz_share_info=7066632402_0_12300_700555110010_7066634402_referral&laz_token=…&exlaz=…&sub_aff_id=social_share&…
```

Not Freebie links (Page links, see ticket 02):

```
…/upr/router?…&wh_pid=%2Flazada%2Fchannel%2Fbd%2Fslash%2Fslash-choose&…
…/upr/router?…&wh_pid=%2Flazada%2Fmegascenario%2Fbd%2F12-12-sale-2026%2F12-12-sale&…
…/upr/router?…&wh_pid=%2Flazada%2Fchannel%2Fbd%2Felectronics-2024%2FelectroSpace&exlaz=…&dsource=share&laz_share_info=…_copy-shareoffer-campaign-default&laz_token=…
```

## Decisions (grilled 2026-12-09)

- [x] **Recognition** belongs to the Daraz merchant adapter. It is a positive match only: a link that is not recognised is treated as it is today.
- [x] **Short links:** the check runs on the link as expanded (the pipeline already expands `s.`/`c.daraz.com.bd` and shorteners). A link that could not be expanded is treated as it is today; the post is not skipped on suspicion.
- [x] **The whole post is skipped**, including a post that also has product links. Nothing is stripped. An **Album** with a Freebie link in any item is skipped as one post.
- [x] **Order:** the skip is decided after expansion and before anything else is done with the post's links: no link generator call, no draft in the master channel, and the post's products are **not remembered** for spotting a Duplicate (a later clean post of the same products is not a Duplicate of it).
- [x] **Hand-forwarded post:** skipped too, and the bot replies to the forward in the operator chat: "Skipped: this post has a Freebie link."
- [x] **Listened pickup:** skipped with nothing sent to the operator. One log line with the operator, chat, message and matched link. The pickup is settled as other pickups that make no draft are, so the listener's copy is still deleted from its chat with the bot.
- [x] **Listener:** a post in which an unshortened Freebie link is already visible is not forwarded to the bot at all, even when it also has a link of an enabled merchant (it would be skipped anyway, and forwards are scarce in a burst). It still counts as heard and seen.
- [ ] **Source edit** that adds a Freebie link to a followed post: not applied. What is published, or the draft still waiting, keeps its earlier content, and the note under the post in the master channel reads "Source edit not applied: it adds a Freebie link." This is the existing path for an edit that can't be used, with one more reason.
- [x] **Hand-edited draft:** unchanged. A Freebie link the operator types into a draft in the master channel is published as written.
- [x] **Fixed rule:** no setting, no portal control, no schema change.

## Tests

Seam: webhook and fake listener, real Postgres, as in `tests/test_duplicates.py`; recognition in `tests/test_daraz_links.py`.

- [x] Recognition: each of the four sample shapes → Freebie link; `wh_pid` unencoded and percent-encoded; `slash-choose`, a megascenario campaign page, an affiliate-shared channel page, a product page with `laz_share_info` → not.
- [x] Hand forward with only a Freebie link → no draft, the reply in the operator chat.
- [x] Hand forward with a Freebie link and a product link → no draft, the reply, no link generator call.
- [x] Listened post with an `s.daraz.com.bd` link that expands to a Freebie link → forwarded, no draft, nothing sent to the operator, the listener's copy deleted.
- [x] Listened post with an unshortened Freebie link and a product link → not forwarded; the channel's last seen message moves on.
- [x] Short link whose expansion fails → a draft as today.
- [x] Product X with a Freebie link (skipped), then product X alone from a listened channel → a normal draft, not a Duplicate.
- [x] Album with a Freebie link in one item's caption → no draft.
- [ ] Source edit adding a Freebie link to a published followed post → destinations unchanged, the note in the master channel; the same for a draft still waiting.
- [x] A post with only a `slash-choose` or campaign-page link → as today.

## Out of scope

- Converting Page links (ticket 02).
- Telling the operator how many listened posts were skipped. Add a count later if operators ask where posts went.

## Comments

**2026-12-09 (implemented, branch `feature/safeguard-before-link-generation`):**

- **Recognition:** `MerchantAdapter.is_freebie_link`, for Daraz in `app/links/daraz.py`: host `pages.daraz.com.bd` and a `wh_pid` ending in `/slash/slash-share`. It is separate from `matches`, which still does not accept `pages.daraz.com.bd` (Page links stay other links until ticket 02).
- **Pipeline:** a Freebie link gets `LinkStatus.FREEBIE`, after expansion. Expansion stops on reaching one, so the page itself is not fetched. The status is never stored: the post's draft is deleted first.
- **The skip** (`app/review.py` `_skip_for_freebie_link`, from `send_preview`): the webhook only records forwards, so the post is a draft row for a moment. `send_preview` now processes links before it sends "Converting…", so a skipped post shows nothing in the master channel, not even for a moment. `process_links` stores nothing for such a post (`duplicates.spot` is not reached) and returns the link; the draft is then deleted, with one log line "post skipped: it has a Freebie link" carrying the draft, the operator, the listened channel, the source chat and the link as expanded. The forward's message ID is not in it (not stored for a listened post).
- **The reply:** for a hand forward, "Skipped: this post has a Freebie link." is sent in the operator chat before the draft is deleted, so a job stopped in between tells the operator again and never not at all. It is a reply to the forward itself (an album's first item): `send_preview` now carries the forward's message ID. A draft whose conversion was resumed by `/tick` has no such ID, and gets the note as a plain message.
- **Listener:** `worth_forwarding` is false for a post with an unshortened Freebie link, live and in catch-up; `_pick_up` logs it.
- **Not done — Source edit:** following the source (ADR-0009, `.scratch/follow-the-source/`) is not implemented yet, so there is no Source edit to refuse. Tickets 03 and 04 there must treat an edit that adds a Freebie link as one that can't be applied, with the note "Source edit not applied: it adds a Freebie link." `ProcessedPost.freebie_link` is what they should test.
- **Known limits:** a listener forward the webhook can't match to a pickup is taken as forwarded by hand (as before), so its skip is told to the operator. An album part that arrives after its album was closed and skipped becomes a draft of its own, as a late part always did.
- **Reviewed** (standards and spec, two agents): the first version deleted the draft and then queued a clear-up job, which a crash in between would have lost, leaving "Converting…" behind; replaced by the order above.
- Tests: `tests/test_freebie_links.py` (10), `tests/test_daraz_links.py` (20 more). Full suite 496 passed; mypy and ruff clean. User manual updated.

**2026-12-09 — burst.** `docker compose run --rm backend pytest -m burst -s` (`backend/tests/test_burst.py`), on this branch with tickets 01 and 03 in:

- The campaign burst as it was (150 posts, 40 products, no Freebie or Page links): 150 posts in 65 s, shown at 9.2 to 9.3 and published at 18.1 to 18.4 posts a shortened minute, button answered after about 30 ms, over two runs. Within what campaign-burst ticket 11 measured, so processing links before "Converting…" did not slow it.
- A mixed burst, new (`test_a_burst_with_freebie_and_page_links_…`): of every ten posts one has a Freebie link in sight, one has it behind a short link, and one has only a Page link (three pages, each shared with its own tracking). 150 posts in 53 s over two runs: 15 not forwarded, 15 forwarded and skipped, 15 Page link posts and 28 products published to each of three destinations, 77 Duplicates held. Nothing of a post with a Freebie link reached any chat, Daraz was asked once per product and once per page and never for a skipped post's product, no 429, no failed job, nothing left converting.
- Not done: a live burst on the testing deployment.

**2026-12-10 — partly replaced by ticket 04.** Client feedback: a post with a Freebie link and a product or Page link is no longer skipped; its Freebie links are removed and it waits for the operator. Replaced here: "the whole post is skipped, including a post that also has product links", the hand-forward reply in the operator chat and the silent listened skip (every skip is now told in the master channel), the listener's filter, and the Source edit item. See `04-remove-freebie-links-from-posts-with-products.md`.
