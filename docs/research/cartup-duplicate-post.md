# Research: a duplicate post was published for Cartup, though duplicates are held for Daraz

Date: 2026-12-21. Status: research note. No code has been changed. Not confirmed against
production data: this machine has none for the incident (see "What could not be verified").

## Update, 2026-12-21: the links from the two posts settle it

The reporter supplied the three links that both posts carried, in the same order and
under the same title. Each was requested once, without following the redirect:

| Link | Leads to |
|---|---|
| `cartup.trk2afse.com/2XJht1` | `cartup.com/sl-dpb/mega/mega-early-bird` |
| `cartup.trk2afse.com/8Y2xz4` | `cartup.com/sl-dpb/mega/mega-year-end-sale-26-teasing` |
| `cartup.trk2afse.com/wKsW41` | `cartup.com/sl-dpb/mega/mega-top-deals-main` |

All three are **campaign pages**, not products. The Cartup adapter reads `/sl-dpb/…` as a
Page link with the key `cartup:page:…` (`backend/app/links/cartup.py:70-71,133-134`), and
the fingerprint leaves page and shop keys out (`backend/app/duplicates.py:86-96`). A post
with only Page links therefore has no fingerprint: it is neither checked nor remembered
(`duplicates.py:107-109`), and both copies auto-publish. This is the rule ADR-0008 added on
2026-12-09 ("Pages are not products … A post with only Page links is neither checked nor
remembered"), not a Cartup fault: a Daraz post with only campaign-page links would be
published twice as well. The Daraz duplicates that are held are product posts.

That the links are identical in both posts fits: a Page link's affiliate link is cached by
its key for seven days (`backend/app/config.py:137-139`), so the second post got the same
short links. The links all resolved, so candidate 1 below (an unresolved link) is not what
happened; the cause is candidate 6's rule applied to a post with no products at all.

Not verified: the production rows and logs. The expected trace is no `remembered_posts`
row for either post.

Fixed by ADR-0014: a post with no product is now compared on its set of pages and shops,
for every merchant.

The sections below are the research as written before the links were known.

## Reported symptom

The same Cartup deal was published twice, the first post at about 12:38 AM BST and the
second at about 12:55 AM, 17 minutes apart. The reporters say the duplicate check works
for Daraz. The date was not given.

"BST" is Bangladesh Standard Time, UTC+6: an operator's timezone defaults to `Asia/Dhaka`
(`backend/app/models.py:44`), and Britain is not on summer time in December. The service
logs in UTC, so the two posts are at about **18:38 and 18:55 UTC on the previous calendar
day**.

## Short answer

**The cause cannot be determined from the repository alone.** What the code does
establish is where to look.

1. From the moment a post's links are processed, Daraz and Cartup posts run through the
   same code. The duplicate check has exactly two merchant-specific inputs: **whether a
   link yields a product key, and what that key is** (`backend/app/duplicates.py:80-97`).
2. A post whose links yield **no product key** is not checked, is not remembered, and is
   still a clean draft, so it auto-publishes (`duplicates.py:107-109`,
   `backend/app/review.py:532-541`). This is by design for store pages (ADR-0008, "No
   product keys, no check") and a test asserts it
   (`backend/tests/test_duplicates.py:495-507`).
3. **Most likely cause (inference, medium-low confidence):** the Cartup link of the second
   post did not resolve to a product, so the post had no product key. A Cartup affiliate
   link is an Affise *click-tracking* link (`cartup.trk2afse.com`), and the system learns
   its product only by clicking it from the server. When Affise does not send the click
   on to the product, the link becomes "unresolved", with no key. Observed today: Cartup's
   Affise answers a click it refuses with `302 Location: /disabled.html`, which the
   pipeline turns into exactly that (reproduced offline, see Evidence 4). Affise documents
   that it can refuse **repeated clicks from the same cookie**, and the server keeps
   cookies between expansions (`backend/app/main.py:53`). A copy of a deal is, by
   definition, a repeated click. Whether Cartup's offer has that filter switched on is
   **not verified**.
4. Several causes that have nothing to do with the merchant would produce the same
   symptom, and with one reported incident they cannot be excluded (ranked below).

**The single most useful check:** look at the Cartup link in each of the two published
posts in a destination channel.

| What the two posts carry | What it means |
|---|---|
| The second (or both) carries a link that is **not the operator's** short link (the source's own link, unchanged) | The link was unresolved: no product key, no check. Candidate 1. |
| Two **different** short links of the operator's | Two different product keys (two slugs). Candidate 2. |
| The **same** short link of the operator's in both | The keys were equal, so the check was bypassed some other way. Candidates 3 to 6. |

This works because Affise gives the same short code for the same affiliate, offer and
path (`.scratch/cartup/spec.md`, "The same input gives the same code"), and because an
unresolved link is published as it arrived (`backend/app/links/pipeline.py:112-118`:
only product links get a published URL).

## The earlier duplicate fix, and what it covers

- ADR-0008 (2026-12-06), `docs/adr/0008-duplicates-are-held-for-review.md`: a listened
  post whose set of product keys equals a recent post's is held for review.
- ADR-0011 (2026-12-14), `docs/adr/0011-only-a-decided-post-makes-a-duplicate.md`,
  commits `e276f3e`, `884e932`, `cd4e6c3`, merged in `7a15769` (release 2026-12-16): only
  a *decided* post (published, partly published, possibly published, rejected, or being
  published) makes a later one a Duplicate, and the check runs twice.

The mechanism, in `backend/app/duplicates.py`:

- `fingerprint` (80-97): SHA-256 of the sorted set of the post's product keys, leaving
  out page and shop keys. **`None` when there is no product key.**
- `spot` (100-126), called when links are processed
  (`backend/app/links/drafts.py:88`): returns at once when the fingerprint is `None`
  (107-109); checks only a draft with a `listened_channel_id` (111-117); then remembers
  the post in `remembered_posts`.
- `already_decided` (129-148), called at the instant of auto-publishing
  (`backend/app/review.py:546`): returns `False` for a hand forward (138-139) and for a
  draft with no remembered fingerprint (140-142).
- `_decided` (307-332): the match is on operator, fingerprint, and an outcome of
  `publishing` or a decided outcome within the duplicate window. `None` when the window
  is switched off (313-315).

Cartup was added afterwards (`dbded16`, `ef3505c`, `d05f78c`, `b2b6eea`, release
2026-12-17). It added no duplicate logic of its own: it relies on its product keys.

The check therefore does **not** cover: a post with no product key; a post taken as
forwarded by hand; an operator with the window off; a press of Publish now on a held
Duplicate (the note warns, it does not disable: ADR-0011); posts whose product sets
differ.

## Daraz and Cartup, side by side

| Step | Daraz | Cartup | Same? |
|---|---|---|---|
| Listener picks the post up | has a link `DarazAdapter.matches` accepts | has a link `CartupAdapter.matches` accepts (`pickups.py:87-97`) | same code |
| Forward matched to its pickup, draft recorded | `webhook.py:74-136`, `pickups.py:591-643` | same | same code |
| Hosts that name the product without a fetch | `daraz.com.bd`, `www.daraz.com.bd`, `pages.daraz.com.bd` (`daraz.py:26-28,122-126`) | `cartup.com`, `www.cartup.com` (`cartup.py:31,112-116`) | same shape |
| Links that must be fetched first | `s.daraz.com.bd`, `c.daraz.com.bd`: Daraz's own shortener | `cartup.trk2afse.com`: **Affise's click tracker**, short and long form (`cartup.py:34-37`) | **differs**: a third party that counts, filters and can refuse clicks |
| The fetch | `LinkExpander` with the shared `web_http` client (`main.py:53-58`, `expander.py:96-125`), 10 s in all | same | same code. The client keeps cookies (see Evidence 5) |
| Fetch fails or lands elsewhere | `UNRESOLVED`, no product key (`pipeline.py:230-241,253-260`) | same | same code |
| Product key | **numeric item ID** (and SKU) cut out of the last path segment: `daraz:<item>[:<sku>]` (`daraz.py:88,147-152`). The slug text, its case and the host do not matter | **the whole slug, as written**: `cartup:<slug>`, case-sensitive (`cartup.py:64-67,126-129`) | **differs** |
| URL shapes with no key | search, category, brand pages; deeper shop paths | anything but exactly `/product/<slug>`, `/shop/<name>`, `/sl-dpb/…`; a slug with a character outside `[A-Za-z0-9._~-]`; a locale or extra path segment (`cartup.py:122-135`) | **differs** in strictness |
| Fingerprint, `spot`, auto-publish, `already_decided`, `take` | `duplicates.py`, `review.py:510-586` | same | same code |
| Publishing, one delivery per channel | `publishing.py:69-93` | same | same code |

Ran against the adapters (read-only, no network):

```
cartup.com/product/noha_…_7wxnzs                 -> cartup:noha_…_7wxnzs
www.cartup.com/product/noha_…_7wxnzs/?clickid=1  -> cartup:noha_…_7wxnzs   (same)
cartup.com/product/Noha_…_7wxnzs                 -> cartup:Noha_…_7wxnzs   (different key)
cartup.com/en/product/noha_…_7wxnzs              -> None (unresolved)
cartup.com/product/noha_…_7wxnzs/reviews         -> None (unresolved)
cartup.com/product/noha%20electric_kettle        -> None (unresolved)
daraz …/products/odonil-i114800407-s1032614035.html            -> daraz:114800407:1032614035
daraz …/products/ODONIL-other-name-i114800407-s1032614035.html -> daraz:114800407:1032614035 (same)
```

The existing Cartup duplicate test passes a **direct** `cartup.com/product/…` URL
(`backend/tests/test_cartup_conversion.py:294-316`). No test sends a listened Cartup
*tracking* link through the duplicate check, and none covers a tracking link that Affise
does not redirect to the product.

## Candidate causes, ranked

### 1. The second post's Cartup link gave no product key (most likely; inference)

**Verified in code**

- A link on `cartup.trk2afse.com` is a "short link": it is fetched, and the product is
  read from where it leads (`pipeline.py:227-244`, `cartup.py:115-116`).
- If the fetch times out, errors, or ends anywhere but a recognised `cartup.com` path,
  the link is `UNRESOLVED` and has no product key (`pipeline.py:230-241,253-260`).
- With no product key in the post: no fingerprint, no check, no `remembered_posts` row
  (`duplicates.py:95-96,107-109`).
- An unresolved link does not stop auto-publishing. The conditions are: auto mode, no
  *failed* link, no Freebie link removed, fits Telegram, not a Duplicate, not shown yet
  (`review.py:532-541`). `UNRESOLVED` is not `FAILED` (`links/drafts.py:117-118`).
- ADR-0008 already names the risk: "A short link that fails to expand changes the set
  … a real Duplicate can pass."

**Verified outside the repo**

- Evidence 4: Cartup's Affise answers a refused click with `302 Location: /disabled.html`.
- Affise's documentation: a click can be refused ("sent to trafficback") because it is
  not unique, or does not match the offer's targeting (country, IP, user agent), among
  other reasons; a duplicate click is recognised by the **user's cookie**, kept 24 hours,
  with a session of up to 48 hours (Sources).
- The expander's HTTP client keeps cookies across all its requests (Evidence 5).

**Inference, not verified**

- That Cartup's offer has the Duplicate Clicks Filter (or a targeting rule that the
  Singapore server fails) switched on, and that this is what happened at 18:55 UTC.
  Other ways to the same result: the fetch took over 10 s
  (`config.py:125-126`), or the source used a link form the adapter does not read.

**For:** it is the only path that is Cartup-specific *and* fully explains a silent second
auto-publish; Daraz short links go to Daraz's own shortener, not to a click tracker with
uniqueness rules; the failure would strike exactly on a repeated sighting.

**Against:** in the local dev logs, three Cartup drafts converted on 2026-12-16 and
2026-12-17, the last two 19 minutes apart, the second entirely from cache
(`from_cache: 2`), so both links had product keys. Whether those posts carried tracking
links or direct URLs is not in the logs. If the filter refused every repeat click, most
Cartup links would stay unconverted in production, which someone would probably have
noticed; so a refusal, if it happens, is likely occasional or conditional.

**Confirm or eliminate**

- The table at the top (the link in the second published post).
- Production logs for the second draft (18:5x UTC): a `links processed` line
  (`app.links.drafts`) and `auto-publishing` (`app.review`) with **no** `links converted`
  line with `merchant: cartup` for that `draft_id` (`conversion.py:170-176` logs it only
  when a link was pending). An unresolved link never reaches the converter.
- `remembered_posts`: no row with `arrived_at` near 18:55 UTC means the post had no
  product key:
  `select arrived_at, decided_at, outcome, source, fingerprint from remembered_posts where arrived_at between '<date> 18:30+00' and '<date> 19:00+00' order by arrived_at;`
- Decisive experiment, with the operator's consent (it registers clicks on their Affise
  account): from the production host, request one of the operator's own short links
  twice with the same cookie jar, without following redirects, and compare the two
  `Location` headers.

### 2. The two posts named the product by different slugs (possible; inference)

The Cartup key is the slug as written (`cartup.py:126-129`); Daraz's is a numeric ID.
Any difference in the slug gives a different fingerprint, and both posts auto-publish.

**Against:** checked today on Cartup's public site for the one product the repo uses as
its test product: only the exact slug is server-rendered as the product; a changed case,
a changed name part and a dropped suffix all return the same empty shell as a slug that
does not exist. That suggests one working slug per product (one product, server-rendered
HTML only: weak evidence). A seller listing the same item twice would be two products.

**Confirm:** two `remembered_posts` rows near 18:38 and 18:55 UTC with *different*
fingerprints; two different operator short links in the two posts.

### 3. The second post was taken as forwarded by hand (possible; merchant-agnostic)

A draft without a `listened_channel_id` is never a Duplicate (`duplicates.py:111`,
`138-139`; CONTEXT.md, **Re-forward**). That happens when the operator (or their listener
account) forwards the post by hand, or when the listener's forward matches no pickup
(`pickups.py:632-638`, then `webhook.py:98-101`). It auto-publishes only if the
operator's hand-forward approval mode is *Auto-publish when clean*
(`publishing_settings.py:84`). A known instance of the mismatch was found on 2026-12-05
(`docs/research/tempchannel1-manual-review-bypass.md`); the origin matching has been
reworked since (`pickups.py:545-562,607-619`).

**Confirm:** the result line in the master channel says the post came from "your
forward"; log line `listener forward matched no pickup: taken as forwarded by hand`
(warning, `app.listener.pickups`) or `forward from the operator's own account matched no
pickup`; the `remembered_posts` row at 18:55 has `source` null.

### 4. Someone pressed Publish now on the held copy (possible; by design)

A Duplicate keeps its buttons, and anyone who sees the master channel can press them
(ADR-0010, ADR-0011). If Cartup drafts go to review more often than Daraz ones (Cartup
not connected, or its key refused, makes every Cartup link a Failed link:
`conversion.py:43-45,412-415`), more of them are published by a press.

**Confirm:** the second post's summary in the master channel starts with "Same products
as a post from …, published at 00:38"; log line `duplicate: same products as a post that
was published` (`duplicates.py:342`).

### 5. The duplicate window is off or was shortened (unlikely here)

`_decided` returns `None` with the window off (`duplicates.py:313-315`). It would affect
Daraz as well, which the reporters say works.

**Confirm:** `select duplicate_window_hours from publishing_settings;`

### 6. The product sets differed (possible; by design)

The sets must be equal (ADR-0008). A second product link in one of the posts, or a link
unresolved in one and resolved in the other, makes them different. Candidate 1 is the
one-link case of this.

### 7. One source post delivered to the bot twice (unlikely)

- A pickup is unique per operator, chat and message (`pickups.py:499-518`), and a pickup
  the bot has seen leaves the forward line (`pickups.py:184-191`).
- A *copy* of a protected channel's post can be sent again after an attempt that got no
  answer (`pickups.py:339-344`), and `match_copy` matches the same pickup again
  (`pickups.py:646-687`). The second draft is still a listened draft, so the duplicate
  check holds it, unless it has no product key (candidate 1 again).
- One draft is never delivered twice to a channel: deliveries are rows made once when
  publishing starts (`publishing.py:69-93`).

## The 17-minute gap

No configured period is 17 minutes, and no combination explains it convincingly:

| Setting | Value | Source |
|---|---|---|
| Draft stuck converting, re-queued by `/tick` | 10 min | `config.py:84` |
| `/tick` cadence in production | every minute | `docs/deployment-production.md:18` |
| Forward matched to its pickup within | 10 min | `config.py:192` |
| Listener FloodWait waited out on the spot | up to 5 min | `config.py:189` |
| Copy of a protected post, per attempt (3 attempts) | 5 min | `config.py:200`, `pickups.py:69` |
| Stalled job re-queued | 30 s | `config.py:63` |
| Job retry backoff | 2 s, doubling, 3 retries | `config.py:65`, `jobs.py:27` |
| Catch-up window | 30 min | `publishing_settings.py:29` |
| Duplicate window | 24 h | CONTEXT.md, **Duplicate window** |

The plainest reading is that **two source posts were made 17 minutes apart** (two
channels carrying one deal, or one channel repeating it), which is the case the
duplicate check exists for. That fits candidates 1 to 6. A system retry would more likely
show a gap of seconds, 5 or 10 minutes. Affise's duplicate-click session (up to 48 hours)
covers a 17-minute gap.

## Evidence

1. **Code**, as cited above. All line numbers are at commit `9b3c453` (`main`).
2. **Tests.** `tests/test_duplicates.py:495-507` asserts that two listened posts with an
   unresolved link and no product both auto-publish and nothing is remembered.
   `tests/test_cartup_conversion.py:294-316` covers a Cartup duplicate with a direct URL
   only.
3. **Local logs** (`docker logs backend-backend-1`, 2026-12-16 to 2026-12-21 UTC): a
   development instance with three forwards in all; nothing from the incident. Its
   database container is not running and was not started.
4. **Affise's answer to a refused click** (one request on 2026-12-21, with the made-up
   affiliate ID `99` that the tests use, redirects not followed):
   `GET https://cartup.trk2afse.com/click?pid=99&offer_id=7&path=%2Fproduct%2F<slug>` →
   `302`, `Location: /disabled.html`, no `Set-Cookie`. `/disabled.html` answers `200
   text/html`, 111 bytes. Fed to the real pipeline through a mock transport (first click
   redirected to a product, second to `/disabled.html`):

   ```
   1 pending    https://cartup.com/product/kettle_1?clickid=abc  cartup:kettle_1
   1 fingerprint: 2fd4e0b5…
   2 unresolved https://cartup.trk2afse.com/disabled.html  None  "not a product, page or shop"
   2 fingerprint: None
   ```

   This shows what a refused click becomes. The refusal reason here was an unknown
   affiliate; that a non-unique or mistargeted click gets the same answer is assumed.
5. **Cookies.** The expander's client is `httpx.AsyncClient()` with defaults
   (`main.py:53`). httpx 0.29.0 stores every response's cookies on the client and sends
   them with later requests (`httpx/_client.py:1737` `self.cookies.extract_cookies(response)`,
   `_merge_cookies` at 413). The merchant client was built to keep none, for a different
   reason (`links/merchants.py:173-182`); the expander's was not.
6. **Cartup slugs.** Six `GET`s to `cartup.com/product/…` on 2026-12-21: the test
   product's exact slug returns its page (title, canonical URL); a trailing slash
   redirects (308) to it; a changed case, a changed name, a dropped suffix and a made-up
   slug return an identical shell without the product.

## What could not be verified

- Anything about the incident itself: which channels, which links, which drafts. No
  production log or database was read.
- Whether Cartup's Affise offer filters duplicate clicks or targets by country, and what
  it answers to a repeated click from the production server.
- Whether the second published post carried the operator's link.
- Whether the same Cartup product can be reached through two slugs (one product checked).
- The operator's settings: duplicate window, hand-forward approval mode, the approval
  modes of the channels involved, whether Cartup was connected at the time.

## Suggested direction for a fix (description only)

Decide after the check at the top says which candidate it was. If it is candidate 1:

- **Do not learn a Cartup product by clicking a tracking link when the link already says
  it.** The long form carries the page in its `path` parameter
  (`.scratch/cartup/spec.md`, "How Cartup's affiliate program works"); it can be read
  without a request. Only the short form needs one.
- **Expand without cookies**, as the merchant client already does, so that one expansion
  cannot make the next one a "repeat" visitor. Worth doing whatever the cause turns out
  to be.
- **Treat a merchant short link that did not lead to a product as unsafe to
  auto-publish.** Today an unresolved merchant link is published as it arrived, crediting
  another affiliate, with no review and no duplicate check. The code already knows the
  case (`LinkResult.may_hide_a_product`, `pipeline.py:107-110`, used for Freebie posts).
  Holding such a draft for review would close the gap for Daraz short links too. This
  changes the definition of **Clean draft** in CONTEXT.md and ADR-0008's "No product
  keys, no check", so it needs a decision, not only a patch.
- **Log why a merchant link was unresolved**, with where it ended, so the next report can
  be answered from the logs.
- Add a test: a listened Cartup tracking link whose second expansion is refused.

If it is candidate 2, the key needs a part of the slug that is stable (only if Cartup
really serves one product under several slugs, which today's check did not show). If it
is 3 to 6, the fix is not in the Cartup adapter.

## Sources

- Repository at `9b3c453`: files, lines and commits as cited.
- Affise help center, "Trafficback reasons":
  <https://help-center.affise.com/en/articles/6547361-trafficback-reasons> (Non-unique
  click, Duplicate Clicks Threshold, Mistargeting by country, IP and user agent).
- Affise help center, "Click uniqueness":
  <https://help-center.affise.com/en/articles/6502737-click-uniqueness> (the click ID
  cookie, session duration, unique session identifier), as returned by a search of the
  help center; the page itself was not opened.
- Affise help center, "Trafficback":
  <https://help-center.affise.com/en/articles/6541479-trafficback>, as returned by the
  same search.
- httpx 0.29.0, installed source: `backend/.venv/lib/python3.12/site-packages/httpx/_client.py`.
- `cartup.trk2afse.com` and `cartup.com`, requested on 2026-12-21 as described in
  Evidence 4 and 6.
