# 03 — Convert Page links

**What to build:** A **Page link** (a Daraz campaign or feature page on `pages.daraz.com.bd`) is converted into the operator's affiliate link like a product link. See the **Page link** entry in `CONTEXT.md`, and ticket 02 for what the Link Convertor does with such links.

**Blocked by:** 02 (resolved).

**Status:** done

## Why

Customers want Page links converted, and Daraz's Link Convertor converts them (ticket 02). The system never asks: the Daraz adapter does not match `pages.daraz.com.bd`, so a Page link is an **Other link**, published as it is, with whatever affiliate's tracking it arrived with.

## Decisions (settled 2026-12-09, after the spike)

- [x] **What a Page link is:** a link on `pages.daraz.com.bd` with a `wh_pid` query parameter, which names the page. A Freebie link (ticket 01) is not one: it is recognised first and its post skipped.
- [x] **Clean URL:** `https://pages.daraz.com.bd<path>?<query>` with `wh_pid` and the display parameters kept, in their order and as written, and only tracking removed: `spm`, `scm`, `exlaz`, `dsource`, `laz_share_info`, `laz_token`, `laz_trackid`, `mkttid`, `clickTrackInfo`, and anything starting with `sub_` or `utm_`. No fragment. (Not `wh_pid` alone: whether the app shows the page the same way without the display parameters was not checked.)
- [x] **Product key:** `daraz:page:<wh_pid, decoded>`, e.g. `daraz:page:/lazada/megascenario/bd/12-12-sale-2026/12-12-sale`, so the affiliate link cache works per page whatever the display parameters. A `wh_pid` too long for the key column (100 characters) is replaced by a digest of it.
- [x] **Converted like a product link:** pending → converted or cached; the affiliate link replaces it at its place; without one it is published with its Clean URL.
- [x] **Refused or failed:** a **Failed link**, like a product link: the draft is not clean, and offers Retry and Publish anyway.
- [x] **Duplicates:** pages do not count. A post's fingerprint is taken from its products only, so a post with only Page links is never a Duplicate (as today), and a product posted with a Page link is a Duplicate of the same product posted alone.
- [x] **Listener:** a post in a listened channel whose only merchant link is a Page link is picked up.
- [x] **Other pages on `pages.daraz.com.bd`** (no `wh_pid`): a Daraz link that names nothing to convert, like a store page on `www.daraz.com.bd` ("not a product page").
- [x] **Not in scope:** campaign pages on `www.daraz.com.bd` (none seen in posts; the spike's `www.` variant was made up), and `wh_pid` alone as the Clean URL.

## Tests

Seam: webhook and fake listener, real Postgres; recognition in `tests/test_daraz_links.py`.

- [x] Recognition: the three sample Page links → their product key and Clean URL; tracking removed, display parameters kept in order; a `pages.` link without `wh_pid` → a Daraz link, nothing to convert; a Freebie link → no product.
- [x] Hand forward of a Page link with another affiliate's tracking, Daraz connected → the draft shows the operator's affiliate link; the Link Convertor was asked for the Clean URL.
- [x] The same page again with other tracking and display parameters → the cached link, no second call.
- [x] Daraz refuses the page → a Failed link, Retry and Publish anyway; published anyway → the Clean URL.
- [x] Listened post with only a Page link → forwarded and becomes a draft.
- [x] The same Page link from two auto-publish channels → both publish, neither is a Duplicate; product with a Page link after the same product alone → a Duplicate.
- [x] A Freebie link is still skipped (ticket 01's tests).

## Comments

**2026-12-09 (implemented, branch `feature/safeguard-before-link-generation`):**

- **Adapter** (`app/links/daraz.py`): `matches` accepts `pages.daraz.com.bd`; `extract` returns, for a link there with a `wh_pid`, the product `daraz:page:<wh_pid>` with the cleaned URL (`_page`), and None for a Freebie link or a link without `wh_pid`. Everything after that is the existing path for a product link: conversion, the cache, failed links, retry, the clean URL when published without a link. No schema change.
- **Product key of a page:** `is_page_key` and `PAGE_KEY_PART` in `app/links/merchants.py` say which keys are pages. The key is `daraz:page:<wh_pid>` (a trailing slash dropped) for a page behind the usual path `/wow/gcp/route/daraz/bd/upr/router`. It is `daraz:page:sha256:<40 hex digits>`, of the path and the name, when the key would be longer than 100 characters or the link has another path, so that a page behind another path never shares the usual one's cached link.
- **What counts as a page name:** exactly one `wh_pid`, written as a path of letters, digits and `. _ ~ - /`. Anything else (blank, control characters, two `wh_pid`s) is "not a product page": found in review, where such a value could otherwise reach the database or the review summary.
- **Duplicates** (`app/duplicates.py` `fingerprint`): page keys are left out.
- **Listener:** nothing to change: `worth_forwarding` asks `matches`, and still turns down a post with a Freebie link first.
- **Side effect:** a `pages.daraz.com.bd` link is no longer fetched by the link expander to see where it leads (it is understood as it is). One without `wh_pid` is now listed under Daraz as "not a product page", not under other links.
- **Not checked live:** the conversion was tested against the fake dashboard, whose answers follow ticket 02's spike. Forward one real Page link through the bot before relying on it.
- **Listener, also changed by `matches`:** a listened post whose only Daraz link is a `pages.` link without `wh_pid` is now picked up (a draft with "not a product page"), and a page-only post is skipped and counted while the Daraz connection is expired, like a product post.
- **Left as decided, worth knowing:** the cache is per page, so the affiliate link made for the first share of a page (with its display parameters) is used for later shares with other display parameters, for the cache's lifetime. `taskId` and `ownerId` are not in the tracking list and stay in a Clean URL.
- **Reviewed** (standards and spec, two agents). Fixed after it: the page-name rule above, tracking names written percent-encoded, ADR-0008 and the **Clean URL** glossary entry.
- Tests: `tests/test_page_links.py` (8), `tests/test_daraz_links.py` (17 more); `tests/test_freebie_links.py` updated (other Daraz pages are now converted, not other links). Full suite passed; mypy and ruff clean. User manual updated.

**2026-12-09 — burst.** See the burst note in ticket 01: the mixed burst covers Page links too.
