# 02 — Spike: can the Link Convertor convert a Page link?

**What to find out:** whether Daraz's Link Convertor makes an affiliate link for a page on `pages.daraz.com.bd`, and what the system would need to convert such links. Customers want Page links converted; operators report that the system "could not generate the link using the operator cookie".

**Blocked by:** nothing. Independent of ticket 01, which only makes sure Freebie links are never treated as Page links.

**Status:** resolved (2026-12-09): the Link Convertor converts Page links. The decisions below are still to be grilled, then written up as a ticket to build.

## What is known

- The operators' failure is not a cookie problem. The system has never tried to convert a Page link: the Daraz adapter matches only `www.daraz.com.bd` and the short hosts, and extracts a product only from a product page (`backend/app/links/daraz.py`). A `pages.daraz.com.bd` link is an **Other link**, left in the post as it is; a campaign page on `www.daraz.com.bd` is an unresolved link ("not a product page").
- The Link Convertor spike (`.scratch/sprint-1/issues/02-spike-daraz-link-generator.md`) recorded a product page converting and a non-Daraz URL refused ("Please ensure your inputted url link has correct domain"). It did not try a page on `pages.daraz.com.bd`.

## Samples (from the operator, 2026-12-09)

```
https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?pha=true&hybrid=1&data_prefetch=true&prefetch_replace=1&at_iframe=1&wx_navbar_transparent=true&wh_pid=%2Flazada%2Fmegascenario%2Fbd%2F12-12-sale-2026%2F12-12-sale&spm=a2a0e.tm80335411.campaignbanner.1

https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?hybrid=1&data_prefetch=true&prefetch_replace=1&at_iframe=1&wh_pid=%2Flazada%2Fchannel%2Fbd%2Fslash%2Fslash-choose&hide_h5_title=true&lzd_navbar_hidden=true&disable_pull_refresh=true&spm=a2a0e.tm80335411.icons.d5_LazAuto

https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?hybrid=1&data_prefetch=true&prefetch_replace=1&at_iframe=1&wh_pid=%2Flazada%2Fchannel%2Fbd%2Felectronics-2024%2FelectroSpace&exlaz=…&dsource=share&laz_share_info=7066658284_1_9300_700009863871_7066660284_copy-shareoffer-campaign-default&laz_token=…
```

The third carries another affiliate's tracking (`exlaz`, `laz_share_info`, `laz_token`).

## To do

- [x] In the dashboard's Link Convertor, paste each sample as it is. Record the answer (`success`, `message`, `data.shortLink`).
- [x] Paste each again with only the parameters that look like the page, then with `wh_pid` alone. Record which still convert and which still open the right page. (Opening was checked in a desktop browser only, not in the app.)
- [x] For the third sample, check that the link made credits the operator, not the affiliate in `exlaz`.
- [x] Open a short link the Convertor made for a page and record where it expands to.
- [x] Try a campaign page on `www.daraz.com.bd` (not `pages.`). (The same router path on `www.`, not a page found in the wild.)

## Answer

Run on 2026-12-09 against `POST https://adsense.daraz.com.bd/newOffer/link-convert-v2.json` (the request the Link Convertor dialog makes, the one `DarazAdapter.generate` sends), body `{"jumpUrl": <url>, "subIdTemplateKey": ""}`, from a logged-in dashboard session.

**Every variant converted**: HTTP 200, `success: true`, `resultCode: 1`, empty `message`, a `data.shortLink` of the usual shape (`https://s.daraz.com.bd/s.XXXXX?cc`) and a `data.deepLink`.

| # | `jumpUrl` | Converted |
|---|---|---|
| 1a | 12.12 campaign page, as shared (with `spm`) | yes |
| 1b | the same without `spm` | yes |
| 1c | the same with `wh_pid` alone | yes |
| 2a | `slash-choose`, as shared | yes |
| 2b | `slash-choose` with `wh_pid` alone | yes |
| 3a | `electroSpace`, as shared, with another affiliate's `exlaz`, `laz_share_info`, `laz_token` | yes |
| 3b | the same with the tracking removed | yes |
| 3c | the same with `wh_pid` alone | yes |
| 4 | the router path on `www.daraz.com.bd` with the campaign's `wh_pid` alone | yes |

What the answers show:

- **The operators' failure is ours, not Daraz's or the cookie's.** The Link Convertor makes an affiliate link for a Page link; the system never asks it to.
- **The deep link is the `jumpUrl` with tracking appended.** `data.deepLink` is `daraz://bd/web/pages/wow/gcp/route/daraz/bd/upr/router?…` (`…/web/www/…` for case 4): every parameter of the `jumpUrl` in order, then `exlaz`, `dsource`, `laz_share_info`, `laz_token`, `dsource`. Parameters we send are kept as they are (`spm` included), so what we send as the Clean URL is what the reader's app opens.
- **Another affiliate's tracking is replaced, not kept.** For 3a the deep link has one `exlaz` and one `laz_share_info`, both new; the `laz_share_info` carries the logged-in account's ID, not the ID that was in the shared link. Removing the tracking first (3b) gives the same shape. So cleaning is not needed for the credit, only for the system's own rule that a Clean URL credits nobody and for a stable product key.
- **`wh_pid` alone is enough to name the page.** 1c and 3c convert, and `https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?wh_pid=…` opens the right page in a desktop browser ("12.12 Sale", "ElectroSpace"). Not checked: whether the app shows the page the same way without `hybrid=1`, `at_iframe=1`, `hide_h5_title=true` and the other display parameters. The shared links all carry them, so the safe Clean URL keeps the display parameters and drops only tracking (`spm`, `exlaz`, `dsource`, `laz_share_info`, `laz_token`, `sub_*`, `laz_trackid`, `mkttid`, `utm_*`).
- **A generated short link expands to the Page link.** `https://s.daraz.com.bd/s.XXXXX?cc` answers 200 with a page (no HTTP redirect) whose script sends the browser to `https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?<the jumpUrl's parameters>&exlaz=…&dsource=share&laz_share_info=…&laz_token=…`. The system's `LinkExpander` already reads that page: run on the saved body, it returns the `pages.daraz.com.bd` URL with its `wh_pid`. So another channel's short link to a Page link (or to a Freebie link, ticket 01) is expanded today.
- **`slash-choose` converts too**, like any other page. Not tried: whether the Convertor accepts a Freebie link (`slash-share`); ticket 01 skips those before any conversion.

## Decisions to grill, now the answers are in

- What a Page link's **Clean URL** is: which parameters are the page and which are tracking.
- What its **Product key** is (`daraz:page:<wh_pid>`?), since the affiliate link cache and Duplicate spotting both work on product keys. Should two posts with the same campaign page be Duplicates? Today's rule says a post with only a campaign-page link is never one.
- Whether the glossary gains **Page link**, and whether **Product key** still fits a page.
- Whether a listened post whose only merchant link is an unshortened Page link is picked up (today it is not: the host doesn't match).
- What a Page link that Daraz refuses becomes: a **Failed link** (blocks auto-publish, offers retry) or left as it is.

## Comments
