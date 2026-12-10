# 01 — Remove Social links

**What to build:** A link to WhatsApp or YouTube is taken out of every post, with its line when nothing else is on that line. See the **Social link** entry in `CONTEXT.md`.

**Blocked by:** nothing.

**Status:** done

## Why

Client feedback: source channels put their own WhatsApp groups and YouTube channels in their posts, often as a promotion line in every post. Today those are **Other links**, published as they are, so the operator's readers are sent to the source channel's WhatsApp and YouTube.

## Decisions (grilled 2026-12-10)

- [x] **What a Social link is:** a link whose host is `wa.me`, `whatsapp.com` or `youtube.com` (any subdomain of those two: `chat.`, `api.`, `www.`, `m.`), or `youtu.be`. A fixed list, kept in one place in the code: no setting, no schema change. Telegram invites stay **Other links**.
- [x] **Short links:** decided after expansion: a short link or redirect that leads to a Social link is one, removed at the short link's place. A link that could not be expanded is not removed on suspicion. A Social link in sight is known without being fetched.
- [x] **Removal, with its line:** the link is deleted; if the rest of its line has no other link (a URL, a link behind text or a mention) that stays in the post, the whole line goes too. A link behind text whose line holds nothing else loses its line; on a line with another link, it loses only its link. A button is dropped. Freebie links and links to the source channel keep their removal (the link alone).
- [x] **Clean draft unaffected:** removing Social links does not stop a draft from auto-publishing.
- [x] **Review summary:** one line `Removed 2 WhatsApp or YouTube links.` (`1 … link.`). The Result line of an auto-published draft does not mention it.
- [x] **Follows from the rules:** a post with only Social links becomes a draft without them, as any post without a merchant link; a Freebie link with only Social links is skipped (Freebie ticket 04, case 1); the listener is unchanged (a Social link is not a merchant's); Duplicates unaffected; a hand-edited draft is published as written; a Source edit is converted again like any post; an album's caption follows the same line rule.

## Tests

Seam: webhook and fake listener, real Postgres, as in `tests/test_freebie_links.py`; removal in `tests/test_link_detection.py` or a unit test of `content.remove`.

- [x] Each host shape → removed; `whatsapp.com.evil.example` and `notyoutube.com` → kept.
- [x] A promo line `📢 Join our WhatsApp group: <link>` → the whole line gone, the deal kept.
- [x] `Buy: <daraz> | Video: <youtube>` → only the YouTube link gone.
- [x] A link behind text alone on its line → the line gone; beside a product URL → only the link gone, its text kept.
- [x] A WhatsApp and a YouTube link on the same line → the line gone, once.
- [x] A button → dropped.
- [x] `bit.ly` leading to `youtu.be` → removed; a Social link in sight is not fetched.
- [x] A listened post in an auto-publish channel with a WhatsApp line → auto-published without it.
- [x] The summary line, singular and plural.

## Comments

**2026-12-10 (implemented, branch `feature/safeguard-before-link-generation`):**

- **Recognition:** `app/links/social.py` `is_social_link`: the host is `wa.me`, `whatsapp.com`, `youtube.com` or `youtu.be`, or a subdomain of one. The pipeline marks such a link `LinkStatus.SOCIAL` after expansion, and counts it as understood, so one in sight is not fetched.
- **Removal:** `content.remove(…, whole_lines=…)`: for a Social link's line, if every link entity on it (URL, link behind text, mention) is being removed, the line goes with one line break (`_line_to_delete`, shared with the blank-line case of `_span_to_delete`); otherwise the link is removed as any other. Several Social links on one line delete it once.
- **Summary:** `link_summary` adds "Removed N WhatsApp or YouTube link(s)."; `_auto_publish` is unchanged.
- **Tests:** `tests/test_social_links.py` (21, with the host shapes as parameters).
