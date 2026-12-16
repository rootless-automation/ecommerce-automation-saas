# Spec: Cartup as a second merchant

Status: ready-for-agent

## Problem Statement

The system converts Daraz links only. A Cartup link in a forwarded post is an **Other link**: it is published as it arrived, carrying another affiliate's tracking, and a listened post with only Cartup links is not picked up. The operator has a Cartup affiliate account and wants Cartup posts handled by the same rules as Daraz posts.

The Daraz connection is a pasted cookie session that ends without warning. Before building Cartup, the operator asked whether Cartup can do without cookies.

## Solution

Cartup becomes a second **Merchant** with its own **Merchant adapter**. Every post rule is the one Daraz has. Its **Merchant connection** is an API key, not a login session: no cookies, nothing to keep alive. Daraz is unchanged.

Settled on 2026-12-16 in a grilling session with the operator, against the operator's logged-in Cartup affiliate dashboard.

## How Cartup's affiliate program works

All observed on 2026-12-16 unless marked.

- Cartup's affiliate program is hosted on Affise: the dashboard is `cartup.affise.com`, its API `api-cartup.affise.com`, its tracking host `cartup.trk2afse.com`.
- An account has an affiliate ID (`pid`) and sees the program's offers. The operator's account has one live offer, `Cartup_Affiliate_web_app`, id 7.
- The offer's tracking link is `https://cartup.trk2afse.com/click?pid=<pid>&offer_id=<offer>`. A target is added as `&path=<the page's path, URL-encoded>`, e.g. `path=%2Fproduct%2F<slug>`. The path only: no host, no query.
- **Link generator.** The dashboard's ShortLink button calls
  `POST https://api-cartup.affise.com/ui/offers/<offer>/short-tracking-uri`
  with the JSON body `{"affiliate_id": <pid>, "full_uri": "pid=<pid>&offer_id=<offer>&path=<encoded path>"}`
  and gets `{"short_uri": "<code>"}`. The affiliate link is `https://cartup.trk2afse.com/<code>`.
- **Authentication.** The call works with the header `api-key: <key>` alone, with no cookies and no login token. The key is the 32-character hexadecimal one in the dashboard's profile, under Security (`cartup.affise.com/v2/profile/api-key`). The menu's API item is Affise's documentation. With no credentials the answer is `403 {"status":2,"error":"Access denied"}`; with a wrong key, `403 {"status":2,"error":"Invalid token"}`.
- **The same input gives the same code.** Asking again for the same affiliate, offer and path returned the same short link each time.
- `GET /3.2/partner/me` answers 200 with the key: the session check. It returns personal account data (email, phone, address, balances), none of which is to be stored or logged.
- `GET /3.0/partner/live-offers` answers 200 with the key: `offers[]`, each with `id` and a `link` that carries `pid=<pid>&offer_id=<offer>`. Both numbers are read from that `link`.
- A short link answers with one 302 to `https://cartup.com<path>?clickid=<id>`. Verified for a product, a shop and a campaign page.
- Cartup's canonical URL of a product is `https://cartup.com/product/<slug>`. A slug is case-sensitive, and may or may not end in an ID (`noha_electric_kettle_18_liter_950843133264731_7wxnzs`, `mug_free_seylon_family_blend_tea_400g`).

Not verified: how long a key lives (expected: until it is regenerated); that the `/ui/` endpoint is absent from Affise's public documentation (assumed: it is the dashboard's own, and may change without notice); whether shop names are case-sensitive; that a generated link credits an order (only a real order shows it).

## Decisions

1. **Published link:** the Affise short link, as other Cartup affiliates publish.
2. **Connection:** the operator pastes the API key only. Connecting reads the affiliate ID and the offer from `live-offers`, and is refused with a clear message unless exactly one offer is live.
3. **What is converted:** a product (`/product/<slug>`), a **Shop link** (`/shop/<name>`) and a **Page link** (a campaign page, `/sl-dpb/…`). Any other `cartup.com` link names nothing to convert.
4. **Enabled for every operator** from the release, like Daraz. Without a connection, a Cartup link is a **Failed link** ("Cartup isn't connected").
5. **A link Affise won't shorten is a Failed link**, with Retry, Publish anyway (the Clean URL) and Reject. The long tracking link is never published.
6. **Pacing:** Daraz's (a random 1 to 2 seconds between one operator's calls), with no new setting.
7. **Expired** means Affise answered 403 to the key. The operator is told to paste a new API key.
8. **Unchanged:** no SubIDs; no Cartup **Freebie link**; the 7-day affiliate link cache; the hourly connection check; no schema change.

## Links

- **Hosts:** `cartup.com` and `www.cartup.com` (the site), `cartup.trk2afse.com` (short links and long tracking links, both followed to the site).
- **Clean URL:** `https://cartup.com<path>`: the whole query (`clickid` and anything else) and the fragment dropped.
- **Product keys:** `cartup:<slug>`, `cartup:shop:<name>`, `cartup:page:<path>`, as written (not lowercased). A key over 100 characters is replaced by a digest, as for Daraz.

## Issues

1. `issues/01-recognise-and-clean-cartup-links.md`
2. `issues/02-cartup-connection.md`
3. `issues/03-convert-cartup-links.md`
4. `issues/04-portal-and-docs.md`

Built in that order on `feature/14-cartup-integration`.

## Out of scope

- Changing the Daraz connection.
- A per-operator switch for enabled merchants.
- Cartup's category, search and brand pages, and its app's own link forms: no sample from a real post.
- A faster pace for Cartup, and publishing the long tracking link when the short one fails: reconsidered once real traffic shows a need.
