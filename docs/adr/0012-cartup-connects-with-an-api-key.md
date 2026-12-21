---
Status: accepted (2026-12-16). Built in `.scratch/cartup/`.
---

# Cartup connects with an API key, through the dashboard's short-link call

Cartup is the second **Merchant**. Its affiliate program is hosted on Affise (`cartup.affise.com`). The Daraz **Merchant connection** is a pasted login session, which ends without warning and takes posts with it; before building Cartup the operator asked whether it could do without cookies. It can. A Cartup connection is the operator's Affise **API key**, and the **Link generator** is the call the dashboard's own ShortLink button makes, sent with that key and nothing else. Every post rule is the one Daraz links follow.

## Decisions

- **The connection is an API key, not a session.** The operator copies the key from the dashboard's profile (Security tab) and pastes it once. There are no cookies, nothing to refresh and nothing to keep alive. A connection is "expired" when Affise answers 403 to the key, and the operator is told to paste a new one.
- **Only the key is pasted.** When it is saved, the system asks Affise for the account's live offers and reads the affiliate ID and the offer from the one offer's tracking link. An account with no live offer, or more than one, is refused with that reason: the system never guesses which offer a link belongs to.
- **We publish Affise short links** (`https://cartup.trk2afse.com/<code>`), which is what other Cartup affiliates publish. They are made by `POST /ui/offers/<offer>/short-tracking-uri`, with the page's path (no host, no query) as the target. The same affiliate, offer and path always give the same code.
- **What is converted:** a product (`/product/<slug>`), a **Shop link** (`/shop/<name>`) and a **Page link** (a campaign page, `/sl-dpb/…`), each with a short link verified on the operator's account. Since 2026-12-21 a dashboard page (`/dashboard/…`) is a Page link too, at the operator's request; its short link was not checked on the account. The **Clean URL** is the page's address with the whole query dropped.
- **A link Affise won't shorten is a Failed link**, like a Daraz link Daraz refuses: Retry, Publish anyway (the Clean URL, which credits nobody) and Reject.
- **Cartup is enabled for every operator**, like Daraz. Without a connection its links are Failed links, so another affiliate's Cartup link is never published by itself.
- **Calls are paced like Daraz's** (a random 1 to 2 seconds apart per operator) until real traffic shows what Affise tolerates.
- **Nothing of the account is kept but the key and the two IDs.** The session check calls `partner/me`, whose answer is the operator's personal data; only whether it succeeded is used.

## Considered Options

- **A cookie session of the Affise dashboard, as for Daraz:** rejected. It would bring Daraz's expiry problem to a merchant that offers a key.
- **The long tracking link** (`…/click?pid=<id>&offer_id=<offer>&path=<path>`), which needs no call and no credential at all: rejected as what is published. It is long enough to push a caption over Telegram's limit, shows a tracking host and parameters, and is not what Cartup affiliates post.
- **Fall back to the long link when the short-link call fails**, silently or behind Publish anyway: rejected for now. It would make one button mean different things per merchant, and a broken call could go unnoticed. It is the first thing to reconsider if the call proves unreliable, since it is the one way to keep earning without it.
- **The operator types the affiliate ID and the offer ID:** rejected. Three fields to get wrong, and an operator does not know their offer's ID.
- **The offer fixed in code:** rejected. It breaks silently when Cartup replaces the offer, or gives another operator a different one.
- **Convert any `cartup.com` path:** rejected. It would convert the cart and search results, and blur what counts toward a **Duplicate**.
- **Enable Cartup only for operators who connected it:** rejected. Until then other affiliates' links would keep going out, and Daraz has no such rule.
- **A faster pace for an API:** deferred. The call's limit is unknown, and the first sign of one would be Failed links.

## Consequences

- **The short-link call is the dashboard's own** (`/ui/…`), not one of Affise's documented partner calls as far as we know. Affise can change it without notice. If it does, Cartup links become Failed links and drafts stop being clean, which is visible at once; the fix is in one adapter.
- **An API key does not expire by itself**, as far as observed, so a stolen key works until the operator regenerates it. It is sealed by the vault like Daraz's cookies, never returned by the API, and never logged.
- **The key reaches more than link making:** it reads the account's personal data and statistics. The system uses three calls and stores none of their answers.
- From the release, an operator who has not connected Cartup gets Cartup posts as drafts with Failed links, and listened channels pick up Cartup-only posts.
- That a generated link credits an order was not proven: the redirects are right, and the links are the ones the dashboard makes, but only a real order shows it.
