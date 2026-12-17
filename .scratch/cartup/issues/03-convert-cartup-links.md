# 03 — Convert Cartup links

**What to build:** Cartup links in a post are replaced by the operator's Affise short links, and Cartup becomes an enabled merchant for every operator. Every post rule is Daraz's. See `../spec.md`.

**Status:** done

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

- [x] A forwarded post with a product, a shop and a page link → the draft shows three short links; Affise was asked for each clean path once, with the operator's affiliate ID and offer.
- [x] Another affiliate's short link → followed, converted as its target; no `clickid` in what is sent or published.
- [x] The same product again → the cached link, no second call.
- [x] Cartup not connected → Failed links, the draft waits; connected and retried → converted.
- [x] Affise answers 403 mid-post → the connection expires once, the remaining Cartup links fail fast, one alert.
- [x] Affise answers 500, or 200 without a `short_uri` → a Failed link; Publish anyway → the Clean URL.
- [x] A post with a Daraz and a Cartup link → both converted, each by its own connection; one expired → the other still converts.
- [x] A listened Cartup-only post is picked up; with Cartup expired it is skipped and counted.
- [x] The same Cartup product from two auto-publish channels → the second is a Duplicate; a shop-only post never is.
- [x] Test connection converts the test product.

## Comments

**2026-12-16 (implemented, branch `feature/14-cartup-integration`):**

- **Cartup is an enabled adapter** (`enabled_adapters` in `backend/app/links/merchants.py`, after Daraz); `connectable_adapters` from ticket 02 is gone. Nothing else in the pipeline changed: detection, expansion, pacing, the cache, duplicates, auto-publish and the skip while expired already worked per merchant.
- **Messages:** a link with no connection fails with "Cartup isn't connected. Paste your API key in the portal." (Daraz's still says "cookies").
- **What operators see change at release, with or without a Cartup connection:**
  - A Cartup link in a post is a merchant link: without a connection it is a Failed link and the draft waits.
  - Listened channels pick up Cartup-only posts.
  - A post with no merchant link says "No Daraz or Cartup links found — publishing earns nothing" (was "No Daraz links found…").
  - `/health` lists a Cartup connection for every operator.
- **Not checked live:** every test runs against the fake Affise and the fake web. One real Cartup post forwarded through the bot is ticket 04's check.
- **`docs/user-manual.md`** still quotes "No Daraz links found": ticket 04.
- Tests: `backend/tests/test_cartup_conversion.py` (15). Five existing tests updated for the two-merchant wording and the `/health` list. Full suite passed (776); mypy and ruff clean.
