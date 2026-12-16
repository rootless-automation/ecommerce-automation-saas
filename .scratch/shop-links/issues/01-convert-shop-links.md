# 01 — Convert Shop links

**What to build:** A **Shop link** (a seller's shop on Daraz, `www.daraz.com.bd/shop/<name>`) is converted into the operator's affiliate link like a product link. See the **Shop link** entry in `CONTEXT.md`.

**Status:** done

## Why

An operator reported that a product link was converted and a shop link shared from the Daraz app was not. The Daraz adapter recognised the link as Daraz but extracted a product only from product pages and Page links, so a shop link was unresolved ("not a product page"): never sent to the Link Convertor, and published as it arrived, with the other affiliate's tracking.

The operator converted the shop by hand in the dashboard's Link Convertor and got a short link (`https://s.daraz.com.bd/s.Y90fr?cc`), so Daraz does convert shops.

## Decisions (settled 2026-12-11, in a grilling session with the operator)

- [x] **What a Shop link is:** `/shop/<name>` on `www.daraz.com.bd` or `daraz.com.bd`, with or without a closing slash; the name is letters, digits and `. _ -`. A deeper path (`/shop/<name>/…`) is not one.
- [x] **Clean URL:** `https://www.daraz.com.bd/shop/<name>`, with the whole query and fragment dropped. A link into a tab or section of the shop (`?path=…`, `?q=…`) therefore opens the shop's home page.
- [x] **Product key:** `daraz:shop:<name, lowercased>`, so one shop shares one cached affiliate link however its name is capitalised. A name too long for the key column (100 characters) is replaced by a digest of it.
- [x] **Converted like a product link:** pending → converted or cached; a refusal or failure is a **Failed link** with Retry and Publish anyway, published with the Clean URL.
- [x] **Duplicates:** shops do not count, like pages. A post with only a Shop link is never a Duplicate; a product posted with a Shop link is compared on the product alone.
- [x] **Auto-publish:** a post with only a converted Shop link is a Clean draft and auto-publishes.
- [x] **Not in scope:** Daraz's search, category and brand pages, campaign pages on `www.daraz.com.bd`, and Cartup shops. None has a sample from a real post or a proven conversion. They stay unresolved, and the message is now "not a product, page or shop".

## Tests

Seam: webhook and fake listener, real Postgres (`tests/test_shop_links.py`); recognition also in `tests/test_daraz_links.py`.

- [x] Recognition: the reported link and the same shop written other ways → the key and the Clean URL; shop-shaped links that are not a shop's home → nothing to convert; a long name → a digest key.
- [x] Hand forward of the reported link, Daraz connected → the draft shows the operator's affiliate link; the Link Convertor was asked for the Clean URL only.
- [x] The same shop again, linked into a section → the cached link, no second call.
- [x] Daraz refuses the shop → a Failed link, Retry and Publish anyway; published anyway → the Clean URL.
- [x] The same shop from two auto-publish channels → both publish; a product with a Shop link after the same product alone → a Duplicate.
- [x] A short link that leads to a shop → converted as that shop, the shop page not fetched.
- [x] Another Daraz page (search) → "not a product, page or shop".

## Comments

**2026-12-11 (implemented, branch `feature/safeguard-before-link-generation`, at the operator's request, after merging `main` into it):**

- **Adapter** (`app/links/daraz.py`): `extract` returns, for a shop's home page, the product `daraz:shop:<name>` with the bare URL (`_shop`). Everything after that is the existing path for a product link. No schema change.
- **Key of a shop:** `SHOP_KEY_PART` and `is_shop_key` in `app/links/merchants.py`; `app/duplicates.py` `fingerprint` leaves shop keys out.
- **The Clean URL keeps the name as written**; only the key is lowercased. Whether Daraz treats shop names case-sensitively was not checked.
- **Not checked live:** which form the operator pasted into the Link Convertor (the bare URL or the shared one) is not recorded, and the tests run against the fake dashboard. Forward one real shop link through the bot: if Daraz refuses the bare URL it shows as a Failed link with Daraz's reason.
- **Before this change** an unresolved Daraz link did not hold a draft: a shop-only post from an auto-publish channel was already published, with the link as it arrived. It still publishes, now with the operator's link.
- Tests: `tests/test_shop_links.py` (23), one sample flipped in `tests/test_daraz_links.py`. Full suite passed (639); mypy and ruff clean. `CONTEXT.md`, ADR-0008 and the user manual updated.

**2026-12-11 — burst.** The mixed burst (`tests/test_burst.py`) now carries Shop links: of the 15 posts that had only a Page link, 7 have only a Shop link, sharing two shops, each post with its own tracking. Run: 150 posts in 60.7 s; all 7 published to every destination with the operator's link, Daraz asked once per shop, no `exlaz` anywhere in what was sent. The plain burst: 150 posts in 65.0 s, shown at 9.2 and published at 17.5 posts a shortened minute.
