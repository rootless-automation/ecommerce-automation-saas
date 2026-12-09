# 01 — Skip every post that has a Freebie link

**What to build:** A post with a link the system recognises as a **Freebie link** is skipped whole: no draft, nothing in the master channel, nothing published. See the **Freebie link** entry in `CONTEXT.md`.

**Blocked by:** nothing.

**Status:** ready-for-agent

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

- [ ] **Recognition** belongs to the Daraz merchant adapter. It is a positive match only: a link that is not recognised is treated as it is today.
- [ ] **Short links:** the check runs on the link as expanded (the pipeline already expands `s.`/`c.daraz.com.bd` and shorteners). A link that could not be expanded is treated as it is today; the post is not skipped on suspicion.
- [ ] **The whole post is skipped**, including a post that also has product links. Nothing is stripped. An **Album** with a Freebie link in any item is skipped as one post.
- [ ] **Order:** the skip is decided after expansion and before anything else is done with the post's links: no link generator call, no draft in the master channel, and the post's products are **not remembered** for spotting a Duplicate (a later clean post of the same products is not a Duplicate of it).
- [ ] **Hand-forwarded post:** skipped too, and the bot replies to the forward in the operator chat: "Skipped: this post has a Freebie link."
- [ ] **Listened pickup:** skipped with nothing sent to the operator. One log line with the operator, chat, message and matched link. The pickup is settled as other pickups that make no draft are, so the listener's copy is still deleted from its chat with the bot.
- [ ] **Listener:** a post in which an unshortened Freebie link is already visible is not forwarded to the bot at all, even when it also has a link of an enabled merchant (it would be skipped anyway, and forwards are scarce in a burst). It still counts as heard and seen.
- [ ] **Source edit** that adds a Freebie link to a followed post: not applied. What is published, or the draft still waiting, keeps its earlier content, and the note under the post in the master channel reads "Source edit not applied: it adds a Freebie link." This is the existing path for an edit that can't be used, with one more reason.
- [ ] **Hand-edited draft:** unchanged. A Freebie link the operator types into a draft in the master channel is published as written.
- [ ] **Fixed rule:** no setting, no portal control, no schema change.

## Tests

Seam: webhook and fake listener, real Postgres, as in `tests/test_duplicates.py`; recognition in `tests/test_daraz_links.py`.

- [ ] Recognition: each of the four sample shapes → Freebie link; `wh_pid` unencoded and percent-encoded; `slash-choose`, a megascenario campaign page, an affiliate-shared channel page, a product page with `laz_share_info` → not.
- [ ] Hand forward with only a Freebie link → no draft, the reply in the operator chat.
- [ ] Hand forward with a Freebie link and a product link → no draft, the reply, no link generator call.
- [ ] Listened post with an `s.daraz.com.bd` link that expands to a Freebie link → forwarded, no draft, nothing sent to the operator, the listener's copy deleted.
- [ ] Listened post with an unshortened Freebie link and a product link → not forwarded; the channel's last seen message moves on.
- [ ] Short link whose expansion fails → a draft as today.
- [ ] Product X with a Freebie link (skipped), then product X alone from a listened channel → a normal draft, not a Duplicate.
- [ ] Album with a Freebie link in one item's caption → no draft.
- [ ] Source edit adding a Freebie link to a published followed post → destinations unchanged, the note in the master channel; the same for a draft still waiting.
- [ ] A post with only a `slash-choose` or campaign-page link → as today.

## Out of scope

- Converting Page links (ticket 02).
- Telling the operator how many listened posts were skipped. Add a count later if operators ask where posts went.

## Comments
