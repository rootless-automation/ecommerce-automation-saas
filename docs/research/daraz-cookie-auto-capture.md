# Research: collecting the Daraz affiliate cookies automatically

Date: 2026-12-09, updated the same day for mobile browsers. Status: research note. No code was changed and the app was not run. No
Daraz account was logged in to: the only requests made to Daraz were anonymous `curl`
requests to public URLs (results below, cookie values not recorded). Daraz, Lazada, Chrome
and Playwright pages were fetched on 2026-12-09; terms and docs change, so check them again
before acting.

## Question

Today the operator logs in to `adsense.daraz.com.bd`, exports its cookies with
Cookie-Editor, and pastes them into the portal to replace the old ones. The session ends
without warning, and posts that arrive while it is dead are not converted. Can the cookies
be collected automatically?

Asked as a decision: which ways exist (official API, keeping the session alive, automated
login, a browser extension), what each one risks, and what to build.

Claims marked **[code]** were read in this repo. **[docs]** come from the owner's own pages.
**[observed]** were seen in an anonymous request on 2026-12-09. **[inferred]** follows from
those but was not observed. **[unverified]** could not be backed by a primary source.

## Short answer

1. **No official API replaces the cookie, as far as public sources show.** Daraz's
   affiliate agreement mentions only a dashboard, and no API. The Daraz and Lazada Open
   Platforms (OAuth app tokens with refresh tokens) are documented as seller platforms. No
   affiliate link endpoint could be found on them. Their API references are rendered by
   JavaScript or need a developer login, so this note could not read them in full. Ticket
   02's open item still stands: ask Daraz affiliate support in writing. **[docs] +
   [unverified]**
2. **Fully automatic capture (a headless browser logging in with the operator's password)
   is possible in principle, but it is the riskiest option.** The login page loads
   Alibaba's anti-bot and device-fingerprint scripts (baxia, AWSC "um", `ctl.js`). Daraz's
   Terms of Use exclude "any use of data mining, robots, or similar data gathering and
   extraction tools", and Daraz may end accounts without notice. It would also mean
   storing the operator's Daraz password on the server. **[observed] + [docs]**
3. **Semi-automatic capture is practical and low-risk: a small Chrome extension in the
   operator's own browser.** It reads the `daraz.com.bd` cookies, including HttpOnly ones,
   through `chrome.cookies` and pushes them to the backend whenever they change or on a
   timer. This is the same data Cookie-Editor exports today, without the copy and paste.
   It cannot log in for the operator: if Daraz ends the session, the operator still has to
   log in once, and the extension then pushes the new cookies by itself. **[docs] +
   [inferred]**
4. **Whether a session can be kept alive is unknown, and cheap to find out.** The session
   cookies (`lzd_sid`, `_tb_token_`) have no `Expires`, so the server decides when the
   session ends. The backend throws away every cookie Daraz sets on its requests
   (`backend/app/links/merchants.py:125-133`). If Daraz rotates cookies on use, the backend
   copy falls behind the browser's. Log the names and attributes (not the values) of the
   `Set-Cookie` headers Daraz sends, and read `connection_expiries` for how long sessions
   last. **[observed] + [code] + [inferred]**
5. **Most of the lost posts come from this system's own policy, not from the cookie.**
   While the connection is marked expired, listened Daraz-only posts are skipped and never
   caught up (`backend/app/listener/pickups.py:406-418`, sprint 2 ticket 07). Posts that
   arrive before the expiry is noticed are not lost: they become failed-link drafts with
   Retry. So the loss lasts from the alert until the operator pastes new cookies, and only
   one alert is sent. **[code]**
6. **Almost all operators use a phone, and Chrome on Android and iOS runs no
   extensions.** On Android, the extension can run in **Firefox for Android**. On iOS,
   **Safari's extension cookies API does not return HttpOnly cookies**, so it cannot read
   `lzd_sid`. **Orion** (by Kagi) runs Chrome and Firefox extensions on iOS in beta and
   needs testing. The dependable iOS route is a small app of our own that shows the Daraz
   login in a web view and reads its cookies. **[docs] + [unverified]**

**Recommendation.** First, in this repo and without Daraz: hold listened posts during
an expiry instead of skipping them (convert them after reconnect within a time limit),
repeat the expiry alert until the connection is fixed, and check the session more often.
Next, add `Set-Cookie` logging and read the lifetimes. Then build one extension
(auto-push) for Firefox for Android, desktop Chrome and Firefox, and Orion on iOS, and
test it on phones first. If Orion fails, give iOS users a small app with an in-app
login. Do not build server-side automated login. Keep asking Daraz for an official API.

## How the Daraz connection works today

All **[code]**.

| What | Where | Fact |
|---|---|---|
| Credential form | `backend/app/links/daraz.py:69-75` | The operator logs in to `adsense.daraz.com.bd`, exports its cookies as JSON with Cookie-Editor, and pastes them |
| Which cookies are kept | `backend/app/links/cookies.py:62-95`, `daraz.py:95-97` | Every pasted cookie that a browser would send to `adsense.daraz.com.bd` and that belongs to `daraz.com.bd`, minus those already past `expirationDate`. Only `name`, `value`, `domain` and `host_only` are stored. **No cookie names are hard-coded**, and ticket 02 recorded none (`.scratch/sprint-1/issues/02-spike-daraz-link-generator.md`) |
| Storage | `backend/app/connections.py:117-153`, `backend/app/vault.py:1-7` | Sealed with AES-256-GCM under `CREDENTIALS_MASTER_KEY`, bound to `merchant_connection:<user>:<merchant>` |
| Link generator | `daraz.py:28-31`, `99-126` | `POST https://adsense.daraz.com.bd/newOffer/link-convert-v2.json`, body `{"jumpUrl": …, "subIdTemplateKey": ""}`; the `data.shortLink` is used |
| Session check | `daraz.py:32-34`, `128-146` | `GET https://adsense.daraz.com.bd/subId-templates/list.json` |
| Expired means | `daraz.py:159-166` | 401/403, or a redirect whose `Location` contains `login` or is on `member.daraz.com.bd` |
| Cookies Daraz sets back | `backend/app/links/merchants.py:125-133` | Never kept: the client's cookie jar refuses every domain, and redirects are not followed |
| Check cadence | `backend/app/config.py:143-147`, `backend/app/expiry.py:45-79`, `backend/app/tick.py:34-38` | cron-job.org calls `/tick` every 6 hours. A connection is checked only if nothing has proved it working (saved, checked, or a link made) for 5 h 45 min |
| On expiry | `connections.py:301-337`, `expiry.py:134-160` | Active → Expired once, a row in `connection_expiries` (saved at, found expired at), and **one** Telegram alert to the operator's chat |
| Reconnect | `connections.py:117-153`, `portal/src/DarazConnection.tsx:140-165` | The operator pastes fresh cookies; saving resets the status and alert and **deletes the operator's cached Daraz affiliate links** (`connections.py:150`, `379-387`) |

What the anonymous requests showed **[observed]** (`curl`, 2026-12-09, values redacted):

- `GET https://adsense.daraz.com.bd/subId-templates/list.json` without cookies → `302` to
  `https://member.daraz.com.bd/user/login?lzdmflt=p&redirect=…`. This matches what
  `_asks_to_log_in` expects. Ticket 02 had this as "not yet observed". This shows a
  logged-out request; the answer for a session that has *expired* is still
  **[unverified]**.
- `GET https://member.daraz.com.bd/user/login` sets `lzd_cid` (`Expires` one year ahead),
  `lzd_sid` (HttpOnly, no `Expires`) and `_tb_token_` (HttpOnly, no `Expires`), all on
  `.daraz.com.bd`. These are cookies set *before* login. Which cookies the logged-in
  dashboard needs, and their attributes after login, were not observed. **[unverified]**
- The Lazada Open Platform sets cookies with the same names (`lzd_sid`, `_tb_token_`) the
  same way, so this is the Lazada/Alibaba session scheme, not something specific to Daraz.

### What happens to posts when the cookie is dead

All **[code]**.

1. **Between the real expiry and its detection.** A conversion that meets the login
   redirect marks the connection expired, fails that draft's remaining Daraz links fast
   with "connection expired", and queues the alert (`backend/app/links/conversion.py:340-354`).
   The draft is not lost: it goes to review with **Retry**, **Publish anyway** (clean
   URLs that earn nothing) and **Reject** (`backend/app/review.py:52-72`). It is never
   auto-published (`review.py:396-420`). Retry after new cookies converts it
   (`review.py:552-561`).
2. **After the connection is marked expired.** Every listened post whose merchant links
   are all Daraz is **skipped**: counted, not forwarded, marked seen so catch-up does not
   bring it back (`backend/app/connections.py:234-255`,
   `backend/app/listener/pickups.py:406-418`). On reconnect the operator gets one line,
   "Skipped N Daraz posts…" (`backend/app/expiry.py:163-188`). Sprint 2 ticket 07 chose
   this ("Skipped posts are not caught up later"). Manual forwards still become
   failed-link drafts.
3. **How long the gap lasts.** If no conversion runs into the expiry first, detection takes
   up to about 6 hours (`config.py:143-147`). After that, the loss lasts until the operator
   reacts to one Telegram alert, which is never repeated (`expiry.py:134-160`).

So "losing many posts" is mostly step 2. The brief's principle "Never lose a post"
(`docs/ecommerce-automation-saas-brief.md:29`) does not hold for listened posts during an
expiry.

## Option 1: an official API instead of a cookie

| Source | What it shows |
|---|---|
| Daraz Bangladesh Affiliate Agreement, <https://www.daraz.com.bd/daraz-affiliate-program/> **[docs]** | Between the affiliate and Daraz Bangladesh Limited. Daraz provides links and access to a dashboard (clauses 1.13 and 3.5). No API, token, or automated access is mentioned. Nothing about login credentials either way |
| Daraz Open Platform, <https://open.daraz.com/> (title "Daraz Open Platform"), sign-up at <https://iopaccount.daraz.com/register> **[observed]** | Exists. Its API reference is behind a developer account or JavaScript rendering (`/apps/doc/api` answers 404 to a plain request). A seller-integration guide describes it as the seller API: create an app, authorize a store ([Asaan Retail](https://asaanretail.freshdesk.com/support/solutions/articles/150000004261-connect-integrate-your-daraz-store), secondary) |
| Lazada Open Platform, <https://open.lazada.com/> **[docs]** | OAuth: the seller authorizes the app, and the code is exchanged at `/auth/token/create` for an access token and a refresh token. The doc pages are rendered by JavaScript and could not be read with the tools available. Lifetimes (live: access 30 days, refresh 180 days) are only stated by a third-party package ([laraditz/lazada](https://github.com/laraditz/lazada)) **[unverified]**. The only marketing API seen was `/sponsor/solutions/…`, which is sponsored ads for sellers, not affiliate links |
| Lazada affiliate programs (MY/TH/PH pages) **[docs]** | Mention a "Deeplink Generator" and "Smart Deeplink" in the affiliate dashboard. No public API. In Southeast Asia, Lazada link APIs are offered through networks such as Involve Asia (`/deeplink/generate`, API key and secret, 2-hour token; <https://api.involve.asia>). No source links Daraz Bangladesh to such a network |
| Earlier spike, `.scratch/sprint-1/issues/02-spike-daraz-link-generator.md` | Same finding from secondary sources. Its next step is still open: ask Daraz affiliate support "Do you offer an API for generating affiliate links?" and record the written answer |

**Conclusion:** no evidence of an affiliate link API for Daraz Bangladesh. Open Platform
tokens authorize a **seller's store**, and an affiliate account is not a store. Whether a
Daraz Open Platform app could call any affiliate endpoint is **[unverified]**: only Daraz
can answer, and the logged-in API reference was not read.

## Option 2: keeping the session alive

- **What is known.** `lzd_sid` and `_tb_token_` are session cookies with no `Expires`
  **[observed]**. When such a session ends is decided by Daraz's server, not by an expiry
  date in the cookie. Cookie-Editor's `expirationDate` does not tell you when the session
  ends **[inferred]**. The parser keeps cookies with no expiry as live
  (`backend/app/links/cookies.py:120-123`) **[code]**.
- **What is not known.** Whether Daraz uses sliding expiry (each authenticated request
  extends the session), a fixed maximum lifetime, or ends the session on risk signals
  such as a new IP or device. No refresh endpoint is documented **[unverified]**. The
  backend calls Daraz from Render's servers while the operator's browser uses a
  Bangladeshi connection. Whether that shortens the session is **[unverified]**. Logging
  out, logging in again elsewhere or changing the password usually ends older sessions
  on such sites; for Daraz this is **[unverified]**.
- **Something in the code that may matter.** Every response's `Set-Cookie` is discarded
  (`merchants.py:125-133`). On Alibaba-group sites, cookies such as the anti-bot tokens are
  commonly refreshed by the server, so the backend's copy may go stale while the browser's
  stays fresh **[inferred]**. The backend already checks every 6 hours, which would keep a
  sliding session alive if the window were longer than that **[inferred]**.
- **How to find out (cheap):**
  1. `SELECT expired_at - connected_at FROM connection_expiries WHERE merchant='daraz'`.
     The table exists to measure exactly this (`backend/app/models.py:324-337`). A steady
     value (for example always about 24 h or 7 days) points to a fixed lifetime. Scattered
     values point to risk-based or idle expiry.
  2. In `check_session` and `generate`, log the **names** and attributes (`Expires`,
     `Max-Age`, `Domain`) of `Set-Cookie` headers, never the values.
  3. After the backend's copy expires, check whether the operator's browser is still
     logged in. If it is, a browser-fed copy (option 4) would have avoided the expiry. If
     the browser is logged out too, nothing but a new login helps.

## Option 3: automated login with a headless browser

- **Feasible in tooling.** Playwright can save a logged-in context's cookies and local
  storage (`storageState`) and reuse them. It warns that the file can be used to
  impersonate you (<https://playwright.dev/docs/auth>). `launchPersistentContext` keeps a
  whole profile in a `userDataDir`
  (<https://playwright.dev/docs/api/class-browsertype>). **[docs]**
- **Blockers on Daraz's login page** (`https://member.daraz.com.bd/user/login`, fetched
  2026-12-09) **[observed]**:
  - loads `baxiaCommon` and AWSC, Alibaba's anti-bot layer, which can present slider or
    "nocaptcha" challenges;
  - collects a device token (`umidToken` through AWSC `"um"`) and loads `ctl.js`
    ("Group Umid");
  - page flags show phone and password login on, OTP login off and the registration slider
    off. These flags can change at any time, and a challenge at login depends on Daraz's
    risk decision, which cannot be seen from outside **[inferred]**.
  Solving those challenges automatically is bypassing bot detection. This system should
  not do that, and the agent rules for this project forbid it.
- **Terms.** Daraz's Terms of Use, section 2.E "License to Access the Site", give a
  limited licence for personal use. They exclude data mining, robots and similar
  extraction tools, and say a breach revokes the licence without notice. Section 2.A
  lets Daraz end accounts at any time (<https://www.daraz.com.bd/terms-of-use/>) **[docs]**.
  The Affiliate Agreement says nothing about how the dashboard is accessed **[docs]**.
  A robot logging in is closer to what 2.E excludes than the current approach. Today's
  approach (two plain HTTP calls with the operator's own session, paced
  `backend/app/links/conversion.py:54-109`) is also automated access. That risk exists
  already and is noted in the brief (`docs/ecommerce-automation-saas-brief.md:617`).
- **Security.** The server would have to hold the operator's Daraz **password**. Today a
  database leak plus the master key exposes a session that ends by itself. With a stored
  password it would expose the account itself, including payout details.
- **Hosting.** A Chromium browser on Render's free or 512 MB plans
  (`docs/research/keep-awake-with-cron-job-org.md:65`) is tight, and logins from a
  data-centre IP are the kind of signal risk systems flag **[inferred]**. The brief
  already deferred a "remote in-portal browser login (noVNC)" as a large effort
  (`docs/ecommerce-automation-saas-brief.md:46`).

**Verdict:** not recommended. It is the only option that removes the human from the
login, but it is also the most likely to break or to get the affiliate account banned.

## Option 4: a browser extension that pushes the cookies

The operator already uses an extension (Cookie-Editor) for this. A small purpose-built
extension can do the same export without the copy and paste.

What Chrome documents **[docs]**
(<https://developer.chrome.com/docs/extensions/reference/api/cookies>,
<https://developer.chrome.com/docs/extensions/reference/api/alarms>,
<https://developer.chrome.com/docs/extensions/develop/concepts/declare-permissions>):

- `chrome.cookies` needs the `"cookies"` permission plus host permissions for the site
  (here `*://*.daraz.com.bd/*`). Without host permission the call fails.
- The `Cookie` object carries `httpOnly`, `session`, `hostOnly` and `expirationDate` (not
  set for session cookies). The page does not say in so many words that HttpOnly cookies
  are returned. They are returned in practice: Cookie-Editor's export already contains
  the HttpOnly `lzd_sid`, and the portal accepts it **[inferred]**.
- `chrome.cookies.onChanged` fires when a cookie is set or removed, with a cause
  (`explicit`, `overwrite`, `expired`, `evicted`, `expired_overwrite`). An update fires
  two events.
- `chrome.alarms` can run a timer (not more than about once a second). Alarms keep running
  while the device sleeps and catch up on wake. Whether they fire while Chrome is closed is
  not documented. Host permissions can show a warning at install.

A design that fits the current backend **[inferred]**:

1. **Extension** (Manifest V3, installed unpacked or privately by the operator): on
   `onChanged` for `daraz.com.bd` (debounced, so the two events of one update count once)
   and on an alarm (for example every 30 minutes), `getAll({domain: "daraz.com.bd"})`,
   then `POST` the list to the backend. The objects already have Cookie-Editor's shape
   (`name`, `value`, `domain`, `hostOnly`, `expirationDate`), so `cookies.parse_export`
   accepts them as they are.
2. **Authentication of the push:** a per-operator, revocable push token created in the
   portal and stored in the extension, sent over HTTPS. Do not use the portal's session
   cookie, which is CSRF-protected (`backend/app/portal/connections.py:59-76`).
3. **Backend:** a new endpoint that calls `connections.save` **only if** the cookie set
   differs from the stored one or the connection is expired. `save` deletes the
   operator's cached affiliate links (`connections.py:150`, `379-387`), so a push on every
   tick would empty that cache. The other choice is a "refresh" path that replaces the
   secret but keeps the cache when the account is the same.
4. **Logout detection:** when the `lzd_sid` cookie is removed (`cause: "explicit"`), the
   extension can show a browser notification asking the operator to log in again. This
   could come before the backend notices **[inferred]**.
5. **Optional keep-alive:** the alarm can also `fetch` `subId-templates/list.json` from the
   operator's browser, on their own IP, with their own cookies. That helps only if expiry
   is sliding (option 2) **[unverified]**.

Limits: it works only while that Chrome profile is running and logged in, and it
cannot log in for the operator. It does not change the Terms position: it reads the
operator's own cookies in their own browser, as Cookie-Editor does today. The cookie
values also go over the network to the backend, as the manual paste does now.

## Mobile: where the extension can run

Almost all operators manage Daraz from a phone. Chrome for Android and Chrome for iOS do
not run extensions at all, so option 4 needs a different browser on mobile. Searched
2026-12-09.

| Platform | Browser | Can it read `lzd_sid`? |
|---|---|---|
| Android | **Firefox for Android** | **Likely yes.** Firefox's WebExtensions `cookies` API is the same API as Chrome's, gated by the `"cookies"` permission and host permissions ([MDN](https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/API/cookies)). A cookie manager add-on lists Firefox for Android as supported ([Cookie Manager by Rob W](https://addons.mozilla.org/firefox/addon/a-cookie-manager/)). MDN's Android compatibility row is rendered by JavaScript and was not read, so a prototype must confirm it **[docs] + [unverified]**. The extension would be signed by Mozilla as an unlisted add-on and installed from a link |
| Android | Chrome | No: no extensions |
| iOS | Safari | **No.** Apple staff on Apple's developer forums say HttpOnly cookies are not available to `browser.cookies` ([thread 657931](https://developer.apple.com/forums/thread/657931)). Developers also report `getAll()` returning nothing on iOS 18 ([thread 761323](https://developer.apple.com/forums/thread/761323)) **[docs, forum]** |
| iOS | **Orion (by Kagi)** | **Unknown.** Runs Chrome and Firefox extensions on iOS as "preliminary" support ([Orion help](https://help.kagi.com/orion/browser-extensions/ios-ipados-extensions.html)). Recent release notes fix cookie handling for extensions ([release notes](https://orionbrowser.com/updates/orion-iOS-release-notes)). Must be tested **[unverified]** |
| iOS | Chrome | No: no extensions |

**Option 6: our own app with an in-app login (Android and iOS).** A browser, the bot or
the portal cannot read another site's cookies. A native app can read the cookies of the
pages its own web view shows, HttpOnly included: `CookieManager.getCookie` on Android
and `WKHTTPCookieStore.getAllCookies` on iOS **[inferred]** (Apple and Android reference
pages not fetched for this note). The operator logs in to `adsense.daraz.com.bd` inside
the app, and the app pushes the cookies to the same endpoint as the extension. Costs: an
app to build and ship (iOS needs TestFlight or the App Store), operators typing their
Daraz password into our app, and the risk that Daraz's anti-bot scripts treat a web view
as suspicious **[unverified]**.

**For mobile:** build the extension once (Manifest V3 works in Chrome, Firefox and
Orion). Prototype it on Firefox for Android and on Orion for iOS: log in to
`adsense.daraz.com.bd`, check that `lzd_sid` is read, and check that the backend accepts
the push. If Orion fails, decide on option 6 for iOS by how many operators use iPhones.

## Option 5: losing fewer posts, however the cookie is captured

All of these are in this repo, with no Daraz dependency **[code] + [inferred]**:

| Change | Today | Effect |
|---|---|---|
| **Hold, don't skip** listened posts while expired: keep them (the pickups already exist) and forward them on reconnect, within a time limit so stale deals are not posted | Skipped and not caught up (`pickups.py:406-418`; ticket 07) | Removes the loss itself. Reverses ticket 07's "Skipped posts are not caught up later", so the operator must decide. A time limit (for example 6–12 h) keeps old deals out |
| **Repeat the alert** while expired (for example every 2 h, quiet at night) and say how many posts are waiting | One alert per expiry (`expiry.py:134-160`) | Shortens the operator's reaction time, which is now the whole loss window |
| **Check more often**: `/tick` every 1 h, `CONNECTION_CHECK_DUE_AFTER_SECONDS` to about 45 min | 6-hourly (`config.py:143-147`) | Finds the expiry sooner when no conversion meets it. Adds about 18 cheap calls a day to Daraz |
| **One-tap reconnect**: the alert links straight to the portal's Daraz card | Alert text only | Fewer steps for the operator |
| **Learn the lifetime** from `connection_expiries`, then alert *before* the usual expiry | Recorded, not used | Early warning, if lifetimes turn out regular |

## Comparison

| | 1. Official API | 2. Keep-alive | 3. Headless login | 4. Extension push | 5. Hold + alerts | 6. In-app login |
|---|---|---|---|---|---|---|
| Removes the manual paste | Yes | No | Yes | Yes | No | Yes |
| Removes the manual login | Yes | Only if sliding | Yes | No | No | No |
| Reliability | High, if it exists | Unknown | Low: challenges, page changes | High while the browser runs | High | Unknown: Daraz may flag web views |
| ToS / ban risk | None | Low (already making requests) | **High** (ToS 2.E, anti-bot) | Same as today | None | Same as today, if the login passes |
| Stores | App token | Cookies (as today) | **Password** | Cookies (as today) | Nothing new | Cookies (password typed in our app) |
| Effort | Unknown (Daraz's answer) | Small (logging, one query) | Large (browser hosting, upkeep) | Medium (extension, endpoint, token) | Small to medium | Large (two apps, store review) |
| Stops losing posts | Yes | Partly | Partly | Partly | **Yes** | Partly |

## Recommendation

1. **Now:** option 5. Hold listened posts during an expiry (operator decision: it
   reverses ticket 07), repeat the alert, and check every hour. This fixes the loss no
   matter how the cookie is captured.
2. **This week:** option 2's measurement. Query `connection_expiries` and log `Set-Cookie`
   names and attributes. After the next expiry, check whether the browser was still
   logged in.
3. **Then:** option 4, the extension with a push token and a change-only save, built for
   Firefox for Android first (most operators use phones), then desktop Chrome and Orion
   on iOS. If step 2 shows that the browser outlives the backend copy, the extension
   removes most expiries. If not, it still removes the export-and-paste step after each
   login.
4. **For iOS:** if Orion cannot read `lzd_sid`, build option 6 (an app with an in-app
   login) when enough operators use iPhones. Until then, iOS operators keep pasting,
   covered by step 1.
5. **In parallel:** send the question in ticket 02 to Daraz affiliate support in writing.
   If an API exists, it replaces all of the above.
6. **Do not** build server-side automated login (option 3).

## Not verified

- The names of the cookies the logged-in dashboard needs, and their attributes after login
  (no logged-in session was used).
- What `subId-templates/list.json` answers for an **expired** session, as opposed to no
  session.
- Whether Daraz's session expiry is sliding, fixed or risk-based, and whether calls from a
  non-Bangladeshi server IP shorten it.
- The full Daraz and Lazada Open Platform API references: rendered by JavaScript or behind
  a developer login. Claude in Chrome was available but could not be used without
  asking the user which of two connected browsers to use, and this run could not ask.
- Lazada token lifetimes (only a third-party package states them).
- Whether `chrome.alarms` fire while Chrome is fully closed.
- Whether Firefox for Android's `cookies` API returns HttpOnly cookies (MDN's Android
  compatibility row was not read), and whether Orion's extension support on iOS does.
- Whether Daraz's login works inside an Android or iOS app web view.

## Sources

Repo: `backend/app/links/daraz.py`, `backend/app/links/cookies.py`,
`backend/app/links/conversion.py`, `backend/app/links/merchants.py:125-133`,
`backend/app/connections.py`, `backend/app/expiry.py`, `backend/app/config.py:143-147`,
`backend/app/tick.py`, `backend/app/review.py`, `backend/app/listener/pickups.py:406-418`,
`backend/app/models.py:291-337`, `backend/app/vault.py`, `backend/app/portal/connections.py`,
`portal/src/DarazConnection.tsx`, `backend/tests/fake_daraz.py`,
`.scratch/sprint-1/issues/02-spike-daraz-link-generator.md`,
`.scratch/sprint-1/issues/10-daraz-expiry-detection-and-alerts.md`,
`.scratch/sprint-2/issues/07-skip-while-merchant-expired.md`,
`docs/ecommerce-automation-saas-brief.md`.

External (fetched 2026-12-09):

- Daraz Terms of Use: <https://www.daraz.com.bd/terms-of-use/>
- Daraz Bangladesh Affiliate Agreement: <https://www.daraz.com.bd/daraz-affiliate-program/>
- Daraz login page (anonymous): <https://member.daraz.com.bd/user/login>
- Daraz Open Platform: <https://open.daraz.com/>, <https://iopaccount.daraz.com/register>
- Lazada Open Platform: <https://open.lazada.com/>
- Lazada affiliate terms (PH): <https://www.lazada.com.ph/wow/i/ph/corp/affiliate-terms>
- Involve Asia API: <https://api.involve.asia>
- Chrome `cookies` API: <https://developer.chrome.com/docs/extensions/reference/api/cookies>
- Chrome `alarms` API: <https://developer.chrome.com/docs/extensions/reference/api/alarms>
- Chrome permissions: <https://developer.chrome.com/docs/extensions/develop/concepts/declare-permissions>
- MDN WebExtensions `cookies` API: <https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/API/cookies>
- Cookie Manager add-on (Firefox for Android support): <https://addons.mozilla.org/firefox/addon/a-cookie-manager/>
- Apple developer forums, Safari extension cookies: <https://developer.apple.com/forums/thread/657931>, <https://developer.apple.com/forums/thread/761323>
- Orion iOS extensions: <https://help.kagi.com/orion/browser-extensions/ios-ipados-extensions.html>, <https://orionbrowser.com/updates/orion-iOS-release-notes>
- Playwright authentication: <https://playwright.dev/docs/auth>
- Playwright `BrowserType`: <https://playwright.dev/docs/api/class-browsertype>
- Secondary, used only where noted: [Asaan Retail Daraz guide](https://asaanretail.freshdesk.com/support/solutions/articles/150000004261-connect-integrate-your-daraz-store),
  [laraditz/lazada](https://github.com/laraditz/lazada)
