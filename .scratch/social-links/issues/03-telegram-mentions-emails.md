# 03 — Telegram links, @mentions and email addresses are Social links

**What to build:** Telegram links, @mentions and email addresses are **Social links**, taken out of every post with their line when no other link stays on it. See the **Social link** entry in `CONTEXT.md`.

**Blocked by:** 01, 02 (done).

**Status:** done

## Why

Client feedback: source posts also carry their Telegram groups (`https://t.me/+wz9P_iGoxNAwYjc9`), their pages as `@some_page_name`, and Gmail addresses to contact them, all of which went out as they were.

## Decisions (grilled 2026-12-11)

- [x] **Telegram links are Social links:** every `t.me`, `telegram.me`, `telegram.dog` or `tg://` link (invites, public channels and groups, posts, bots), in sight, behind text, a button or where a short link led. Ticket 01's "Telegram invites stay Other links" is reversed.
- [x] **A link or mention of the source channel** keeps its own status and summary line, but now takes its line too when no other link stays on it.
- [x] **Every @mention** (Telegram's `mention` entity) is a Social link. Only what Telegram marks counts: the text is never searched for `@…` (prices like `@৯৯৯৳`, Facebook-style `@Name.Page` are not touched beyond what Telegram marks).
- [x] **Every email address** (Telegram's `email` entity, or a `mailto:` link behind text or on a button) is a Social link, whatever its domain.
- [x] **Review summary:** one line, by kind, only those present: `Removed 2 social media links, 1 @mention and 1 email address.` Telegram links count as social media links.
- [x] **No exemption** for the operator's own channels: a hand edit in the Master channel puts one back.
- [x] **Follows from the rules:** a clean draft still auto-publishes; a post emptied is skipped with a note; Duplicates unaffected.

## Tests

In `tests/test_social_links.py`; the mixed burst in `tests/test_burst.py`.

- [x] `t.me/+…`, `t.me/joinchat/…`, `t.me/chan`, `t.me/chan/12`, `tg://resolve` → removed without fetching.
- [x] `📢 টেলিগ্রাম গ্রুপে জয়েন করুন: t.me/+wz9P…` → the line gone.
- [x] `Follow us: @some_page_name` → the line gone; `Fan {daraz} @dealsbd` → the line kept, the mention gone.
- [x] `📧 deals.bd@gmail.com` and `support@shop.com.bd` lines → gone; `mailto:` behind text → gone.
- [x] A link to the source channel alone on its line → the line gone.
- [x] The summary line, each combination of kinds.
- [x] The mixed burst carries a t.me invite line, an @mention line and an email line.

## Comments

**2026-12-11 (implemented, branch `feature/safeguard-before-link-generation`):**

- **Recognition:** `is_social_link` (`app/links/social.py`) now also takes Telegram links (`telegram.is_telegram_link`) and `mailto:` links. `content.find_links` reads `email` entities as `LocationKind.EMAIL`, removed from the text like a URL or mention. The pipeline marks every @mention not of the source channel, and every email address, `LinkStatus.SOCIAL`; `classify` no longer drops anything, so it returns a `LinkResult` always.
- **Lines:** links of the source channel (`REMOVED`) join Social links in `whole_lines` (`pipeline._WITH_THEIR_LINES`); a Freebie link still goes alone.
- **Summary:** `summary._social_removed` counts social media links, @mentions (by location) and email addresses (by location, or a `mailto:` URL), naming only those present.
- **Tests changed** because the rule changed: the button tests used a t.me button as a link that stays (now another shop); the source-channel test now loses each line holding only a source link, and keeps one line with another shop's link to cover a link behind text losing only its link; the Other links test dropped `@someone` and the t.me button.
- **Tests added** in `tests/test_social_links.py`: nine Telegram link shapes and a lookalike as parameters, the Bengali invite line, @mention lines, email lines with `mailto:`, the summary's combinations. Full suite: 594 passed.
- **Burst:** the WhatsApp, YouTube and Instagram slots take turns by tens with a t.me invite, an @mention and a Gmail address: 150 posts in 61.0 s, none reached any chat, no Social link fetched; the other figures as before.
