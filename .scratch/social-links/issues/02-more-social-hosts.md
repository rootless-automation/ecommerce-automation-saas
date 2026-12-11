# 02 — Facebook, Messenger, Instagram and TikTok are Social links

**What to build:** Links to Facebook, Messenger, Instagram and TikTok are **Social links**, taken out of every post like WhatsApp and YouTube. See the **Social link** entry in `CONTEXT.md`.

**Blocked by:** 01 (done).

**Status:** done

## Why

Client feedback: source posts hide links behind text such as "ভিডিও দেখুন", and while testing these led to Facebook, TikTok and Instagram. Links behind text were already found and sorted by where they lead (ticket 01 removes them for WhatsApp and YouTube), but these hosts were **Other links**, published as they are.

## Decisions (grilled 2026-12-11)

- [x] **Extend the fixed list**, not a rule about hidden links: a link to these hosts goes wherever it is (in sight, behind text, a button, or where a short link led), with the line rule, the emptied-post skip and the Clean draft rule of ticket 01. Hidden links to other hosts (Telegram invites, other shops) stay **Other links**.
- [x] **Hosts**, each with its subdomains: `facebook.com`, `fb.com`, `fb.watch`, `fb.me` (Facebook); `m.me`, `messenger.com` (Messenger); `instagram.com`, `instagr.am`, `ig.me` (Instagram); `tiktok.com` (`vm.`, `vt.` short links included).
- [x] **Not Social links:** Facebook's outbound link wrapper `l.facebook.com` and `lm.facebook.com`. They are followed like a shortener: leading to a merchant, the link is converted; to a Social link, removed; one that can't be followed stays an Other link. Reading its `u=` parameter without fetching is out of scope.
- [x] **Review summary:** `Removed 2 social media links.` (`1 … link.`) replaces `Removed 2 WhatsApp or YouTube links.`; the user manual lists the hosts.
- [x] **Out of scope:** a call-to-action line next to a removed link (`ভিডিও দেখুন 👇` above it) stays; only the link's own line goes. Threads, X and Pinterest are not on the list.

## Tests

In `tests/test_social_links.py`.

- [x] Each new host shape → removed without fetching; `facebook.com.example.net`, `notfacebook.com` → kept.
- [x] "ভিডিও দেখুন" behind a `fb.watch` link alone on its line → the line gone; beside a Daraz link → only its link gone.
- [x] `l.facebook.com` leading to Daraz → converted as a product link; leading to Facebook → removed.
- [x] The summary line, singular and plural.

## Comments

**2026-12-11 (implemented, branch `feature/safeguard-before-link-generation`):**

- **Recognition:** the new hosts join `_SOCIAL_HOSTS` in `app/links/social.py`; `l.facebook.com` and `lm.facebook.com` are excluded (`_NOT_SOCIAL_HOSTS`), so the pipeline fetches them as it does any host it doesn't know.
- **Summary:** `link_summary` says "Removed N social media link(s)."; `CONTEXT.md` and the user manual list the hosts.
- **Tests:** `tests/test_social_links.py`: 17 new host shapes and 3 lookalikes as parameters, the Bengali "ভিডিও দেখুন" link on its own line and beside a product, and the wrapper leading to Daraz and to Facebook. Full suite: 578 passed.

**2026-12-11 — burst.** The mixed burst (`tests/test_burst.py`, `pytest -m burst`) now has five Social link lines in every ten posts: WhatsApp, YouTube and Instagram in sight, "ভিডিও দেখুন" behind a `fb.watch` link and "টিকটকে ফলো করুন" behind a `vm.tiktok.com` link. 150 posts in 61.9 s; none of those lines or links reached any chat, no Social link was fetched; the other figures as before. The line's entity offset is now counted in UTF-16 (the WhatsApp line's `📢` had put it one unit early, which only passed because the URL parser strips the space).
