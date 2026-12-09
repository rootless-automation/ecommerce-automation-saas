# 02 — Spike: can the Link Convertor convert a Page link?

**What to find out:** whether Daraz's Link Convertor makes an affiliate link for a page on `pages.daraz.com.bd`, and what the system would need to convert such links. Customers want Page links converted; operators report that the system "could not generate the link using the operator cookie".

**Blocked by:** nothing. Independent of ticket 01, which only makes sure Freebie links are never treated as Page links.

**Status:** ready-for-human (needs a logged-in affiliate dashboard)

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

- [ ] In the dashboard's Link Convertor, paste each sample as it is. Record the answer (`success`, `message`, `data.shortLink`).
- [ ] Paste each again with only the parameters that look like the page (`wh_pid`, and the display ones: `hybrid`, `data_prefetch`, `prefetch_replace`, `at_iframe`, …), then with `wh_pid` alone. Record which still convert and which still open the right page in the app and in a browser.
- [ ] For the third sample, check that the link made credits the operator, not the affiliate in `exlaz`: does the Convertor replace the tracking, or must it be removed first?
- [ ] Open a short link the Convertor made for a page and record where it expands to (the pipeline will meet these in other channels' posts).
- [ ] Try a campaign page on `www.daraz.com.bd` (not `pages.`), if one can be found.

## Decisions to grill once the answers are in

- What a Page link's **Clean URL** is: which parameters are the page and which are tracking.
- What its **Product key** is (`daraz:page:<wh_pid>`?), since the affiliate link cache and Duplicate spotting both work on product keys. Should two posts with the same campaign page be Duplicates? Today's rule says a post with only a campaign-page link is never one.
- Whether the glossary gains **Page link**, and whether **Product key** still fits a page.
- Whether a listened post whose only merchant link is an unshortened Page link is picked up (today it is not: the host doesn't match).
- What a Page link that Daraz refuses becomes: a **Failed link** (blocks auto-publish, offers retry) or left as it is.

## Comments
