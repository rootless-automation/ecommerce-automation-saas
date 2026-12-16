# 03 — Convert Cartup links

**What to build:** Cartup links in a post are replaced by the operator's Affise short links, and Cartup becomes an enabled merchant for every operator. Every post rule is Daraz's. See `../spec.md`.

**Status:** ready-for-agent

**Blocked by:** 01, 02

## Already built (ticket 02)

The short-link call itself (`CartupAdapter.generate`), with its 403 and failure handling, and Test connection. What is left here: making Cartup an enabled adapter (folding `connectable_adapters` back into `enabled_adapters`), the wording of the conversion messages, and the post-level tests below.

## Decisions

- **The call:** `POST /ui/offers/<offer>/short-tracking-uri`, header `api-key`, body `{"affiliate_id": <pid>, "full_uri": "pid=<pid>&offer_id=<offer>&path=<the Clean URL's path, URL-encoded>"}`. The affiliate link is `https://cartup.trk2afse.com/<short_uri>`.
- **403** → the connection is expired. **Any other failure** (another status, no `short_uri`, no answer) → a **Failed link** with a reason. The long tracking link is never published.
- **Enabled for everyone:** Cartup joins the enabled adapters. Without a connection a Cartup link is a Failed link ("Cartup isn't connected…"); the message must not say "paste your cookies".
- **Listened channels** pick up posts with a Cartup link. A post whose merchants are all expired is skipped, as today; a mixed Daraz and Cartup post comes through while either connection works.
- **Pacing, cache, duplicates, auto-publish, follow, Publish anyway:** the existing rules, per merchant. Shops and pages do not count toward a **Duplicate**.
- **Short links in posts** (`cartup.trk2afse.com/…`) are followed by the existing expander; the site page is not fetched.

## Tests

Seam: webhook and fake listener against the fake Affise, real Postgres, as `tests/test_affiliate_conversion.py` and `tests/test_shop_links.py`.

- [ ] A forwarded post with a product, a shop and a page link → the draft shows three short links; Affise was asked for each clean path once, with the operator's affiliate ID and offer.
- [ ] Another affiliate's short link → followed, converted as its target; no `clickid` in what is sent or published.
- [ ] The same product again → the cached link, no second call.
- [ ] Cartup not connected → Failed links, the draft waits; connected and retried → converted.
- [ ] Affise answers 403 mid-post → the connection expires once, the remaining Cartup links fail fast, one alert.
- [ ] Affise answers 500, or 200 without a `short_uri` → a Failed link; Publish anyway → the Clean URL.
- [ ] A post with a Daraz and a Cartup link → both converted, each by its own connection; one expired → the other still converts.
- [ ] A listened Cartup-only post is picked up; with Cartup expired it is skipped and counted.
- [ ] The same Cartup product from two auto-publish channels → the second is a Duplicate; a shop-only post never is.
- [ ] Test connection converts the test product.

## Comments
