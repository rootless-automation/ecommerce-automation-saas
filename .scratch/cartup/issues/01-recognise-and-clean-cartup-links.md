# 01 — Recognise and clean Cartup links

**What to build:** A Cartup **Merchant adapter** that recognises Cartup links and reads each one's **Product key** and **Clean URL**. Recognition only: it is not yet one of the enabled merchants (ticket 03), so nothing changes for posts. See `../spec.md`.

**Status:** done

## Decisions

- **Hosts:** `cartup.com`, `www.cartup.com` and `cartup.trk2afse.com` are Cartup links.
- **Short links:** every link on `cartup.trk2afse.com` (`/<code>` and `/click?…&path=…`) names its target only once followed.
- **Product:** `/product/<slug>` → `cartup:<slug>`. The slug is kept as written (Cartup's slugs are case-sensitive).
- **Shop link:** `/shop/<name>` → `cartup:shop:<name>`, the name as written. A deeper path is not one.
- **Page link:** `/sl-dpb/<one or more segments>` → `cartup:page:<path>`.
- **Clean URL:** `https://cartup.com<path>`, with the query, the fragment and a closing slash dropped.
- **A key over 100 characters** is replaced by a digest.
- **Anything else on the site** (home, `/category/…`, `/cart`, search) is a Cartup link with nothing to convert.
- **No Freebie link.**

## Tests

Seam: the adapter alone (`tests/test_cartup_links.py`), as `tests/test_daraz_links.py` does for Daraz.

- [x] The operator's samples (a product with and without an ID in its slug, with and without `clickid`; a shop; a campaign page) → the key and the Clean URL.
- [x] The same written other ways (`www.`, `http`, upper-case host, a closing slash, a fragment) → the same key and Clean URL.
- [x] Short links and long tracking links → Cartup links, short, with nothing to read before they are followed.
- [x] Other pages of the site → Cartup links with nothing to convert.
- [x] Look-alike hosts and other merchants' links → not Cartup links.
- [x] A slug, a shop name and a page path too long for a key → a digest key.
- [x] A product whose slug is `page` or `shop` is not mistaken for a page or a shop.

## Comments

**2026-12-16 (implemented, branch `feature/14-cartup-integration`):**

- **Adapter** (`backend/app/links/cartup.py`): `CartupAdapter` with `matches`, `is_short_link`, `is_freebie_link` and `extract`. It has no connection or link generator yet (tickets 02 and 03) and is not in `enabled_adapters`, so no post is handled differently.
- **A product whose slug is `page` or `shop`** gets a digest key (`cartup:sha256:…`): `cartup:page` would read as a page's key.
- **A path segment of `.` or `..`** is never a name: such a link has nothing to convert.
- **Not checked:** whether Cartup treats shop names case-sensitively. They are kept as written, in the key and in the Clean URL.
- Tests: `backend/tests/test_cartup_links.py` (77). Full suite passed (723); mypy and ruff clean.
