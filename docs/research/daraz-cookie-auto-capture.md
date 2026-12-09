# Research: collecting the Daraz affiliate cookies automatically

Date: 2026-12-09. Status: research note with a chosen plan. No code was changed and the
app was not run. No Daraz account was logged in to: the only requests made to Daraz were
anonymous `curl` requests to public URLs (cookie values not recorded). External pages were
fetched on 2026-12-09; terms and docs change, so check them again before acting.

## Question

Today someone logs in to `adsense.daraz.com.bd`, exports its cookies with Cookie-Editor,
and pastes them into the portal to replace the old ones. The session ends without warning,
and posts that arrive while it is dead are not converted. Can the cookies be collected or
replaced automatically?

Claims marked **[code]** were read in this repo. **[docs]** come from the owner's own pages.
**[observed]** were seen in an anonymous request on 2026-12-09. **[sample]** comes from one
operator's logged-in cookie export, read on 2026-12-09 (names and attributes only; no
values are recorded here). **[inferred]** follows from those but was not observed.
**[unverified]** could not be backed by a primary source.

## Constraints

Set by the system owner on 2026-12-09:

- Operators use phones. They can open `adsense.daraz.com.bd` and our portal in a mobile
  browser, and nothing else can be assumed.
- No mobile app: Android and iOS releases cost too much.
- Operators must not share their Daraz login with anyone, and the server must not store
  their passwords.

## Short answer

1. **A dead session cannot be replaced automatically.** A new cookie needs a new login,
   and only the operator may log in. With a mobile browser alone, nothing can hand the
   cookie to the portal: a site cannot read another site's cookies, and the login cookie
   `lzd_sid` is HttpOnly, hidden even from scripts on Daraz's own pages. **[sample] +
   [inferred]**
2. **The session can probably be kept alive much longer.** The backend's copy of the
   cookies is frozen at paste time, and every cookie Daraz sends back is thrown away
   (`backend/app/links/merchants.py:125-133`). Keeping those cookies and checking the
   session every hour may prevent most expiries. Whether it does is **[unverified]** and
   cheap to measure. **[code] + [sample] + [inferred]**
3. **Most of the lost posts come from this system's own policy, not from the cookie.**
   While the connection is marked expired, listened Daraz-only posts are skipped and
   never caught up (`backend/app/listener/pickups.py:406-418`, sprint 2 ticket 07).
   Holding them until the connection works again removes the loss. **[code]**

**The plan:** keep the cookie alive (step 1), hold posts during an expiry (step 2), and
keep today's paste as the fallback (step 3). Add a login inside the portal (step 4) only
if expiries stay frequent. Details are under [The plan](#the-plan).

## How the Daraz connection works today

All **[code]**.

| What | Where | Fact |
|---|---|---|
| Credential form | `backend/app/links/daraz.py:69-75` | Log in to `adsense.daraz.com.bd`, export its cookies as JSON with Cookie-Editor, and paste them |
| Which cookies are kept | `backend/app/links/cookies.py:62-95`, `daraz.py:95-97` | Every pasted cookie that a browser would send to `adsense.daraz.com.bd` and that belongs to `daraz.com.bd`, minus those already past `expirationDate`. Only `name`, `value`, `domain` and `host_only` are stored. No cookie names are hard-coded |
| Storage | `backend/app/connections.py:117-153`, `backend/app/vault.py:1-7` | Sealed with AES-256-GCM under `CREDENTIALS_MASTER_KEY`, bound to `merchant_connection:<user>:<merchant>` |
| Link generator | `daraz.py:28-31`, `99-126` | `POST https://adsense.daraz.com.bd/newOffer/link-convert-v2.json`; the `data.shortLink` is used |
| Session check | `daraz.py:32-34`, `128-146` | `GET https://adsense.daraz.com.bd/subId-templates/list.json` |
| Expired means | `daraz.py:159-166` | 401/403, or a redirect whose `Location` contains `login` or is on `member.daraz.com.bd` |
| Cookies Daraz sets back | `backend/app/links/merchants.py:125-133` | Never kept: the client's cookie jar refuses every domain, and redirects are not followed |
| Check cadence | `backend/app/config.py:143-147`, `backend/app/expiry.py:45-79`, `backend/app/tick.py:34-38` | cron-job.org calls `/tick` every 6 hours. A connection is checked only if nothing has proved it working (saved, checked, or a link made) for 5 h 45 min |
| On expiry | `connections.py:301-337`, `expiry.py:134-160` | Active → Expired once, a row in `connection_expiries` (saved at, found expired at), and **one** Telegram alert to the operator's chat |
| Reconnect | `connections.py:117-153`, `portal/src/DarazConnection.tsx:140-165` | Fresh cookies are pasted; saving resets the status and alert and **deletes the operator's cached Daraz affiliate links** (`connections.py:150`, `379-387`) |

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
   up to about 6 hours (`config.py:143-147`). After that, the loss lasts until someone
   reacts to one Telegram alert, which is never repeated (`expiry.py:134-160`).

So "losing many posts" is mostly point 2. The brief's principle "Never lose a post"
(`docs/ecommerce-automation-saas-brief.md:29`) does not hold for listened posts during an
expiry.

## What the cookies show

One operator's export from `https://adsense.daraz.com.bd/index.htm#!/` **[sample]**. All
cookies are on `.daraz.com.bd`.

| Cookie | Attributes | What it is |
|---|---|---|
| `lzd_sid` | HttpOnly, session (no expiry) | The login session ID |
| `_tb_token_` | HttpOnly, session | Session token, most likely the CSRF token **[inferred]** |
| `lzd_b_csg` | HttpOnly, session | Another session-bound token **[inferred]** |
| `lzd_uid` | session | The operator's Daraz user ID |
| `_m_h5_tk`, `_m_h5_tk_enc` | expire in 7 days | Alibaba's API token; its value carries an issue time on the export day |
| `isg` | expires in about 6 months | Alibaba anti-bot cookie, issued on the export day |
| `xlly_s` | expires in 2 days | Short-lived anti-bot flag |
| `cna`, `lzd_cid` | expire in a year or more | Device and client IDs |

What follows:

- **The login cookies carry no expiry date.** Daraz's server alone decides when the
  session ends, so the expiry cannot be predicted from the cookie. That is why it looks
  sudden. **[sample]**
- **The login cookie is HttpOnly.** No script in a page can read it, so a mobile browser
  alone cannot pass it to the portal. **[sample]**
- **The browser's copy keeps changing; the backend's does not.** `isg`, `xlly_s` and
  `_m_h5_tk` were all reissued on the day of the export. The backend keeps sending the
  values from the paste. Daraz may treat a session that shows old anti-bot cookies, from
  a server IP, as suspicious **[inferred]**.

Anonymous requests **[observed]** (`curl`, 2026-12-09, values not recorded):

- `GET https://adsense.daraz.com.bd/subId-templates/list.json` without cookies → `302` to
  `https://member.daraz.com.bd/user/login?…`. This matches what `_asks_to_log_in`
  expects. The answer for a session that has *expired* is still **[unverified]**.
- `GET https://member.daraz.com.bd/user/login` sets `lzd_cid`, `lzd_sid` and
  `_tb_token_` with `Set-Cookie`, so Daraz's servers do issue these cookies in responses.

### Why the session ends

Not known. The candidates, all **[unverified]**:

1. A fixed lifetime after login.
2. An idle timeout: the backend checks only every 6 hours.
3. A risk signal: the cookie is used from Render's servers, not the Bangladeshi
   connection it was created on, with anti-bot cookies that never change.
4. Rotation: Daraz sends a refreshed cookie and the backend throws it away.
5. An action in the browser: logging out, logging in elsewhere, or a password change.
   Logging in to several operators' accounts from one browser, one after another, would
   end the earlier sessions this way.

Step 1 of the plan addresses 2 and 4 and part of 3. It cannot help with 1 or 5.

## The plan

### Step 1: keep the cookie alive

Backend only. Operators change nothing. Built on 2026-12-09
(`backend/tests/test_daraz_cookie_refresh.py` describes the behaviour).

1. **Read Daraz's replies.** After every Daraz call (`generate` and `check_session` in
   `backend/app/links/daraz.py`), read the `Set-Cookie` headers of the response. Only a
   successful answer counts: one that asks to log in sets a logged-out visitor's cookies,
   and an error page's are not the session's.
2. **Update the stored copy, as a browser would.** A cookie Daraz sets again for
   `daraz.com.bd` takes its new value, a new one is added, and one Daraz deletes is
   dropped. Cookies for any other site are ignored. This does not go through
   `connections.save`, which deletes the operator's cached affiliate links: its own path
   (`connections.refresh`) keeps the cache, the status and `connected_at`. Each call
   reads the stored cookies again first, so drafts converting side by side all send the
   latest.
3. **Check every hour.** Set cron-job.org to call `/tick` hourly and lower
   `CONNECTION_CHECK_DUE_AFTER_SECONDS` to about 45 minutes (`config.py:143-147`). That
   is about 18 more cheap calls a day per connection.
4. **Log names only.** Log the names and attributes (`Expires`, `Max-Age`, `Domain`) of
   the cookies Daraz sends back, never the values. The line reads
   `Daraz set cookies: lzd_sid (domain=.daraz.com.bd path=/ httponly)`. No line means
   Daraz set none.

Keep the rule that one operator's cookies never reach another's calls
(`merchants.py:125-133`): the refreshed cookies are stored per operator, and the shared
client still keeps none.

**How to tell whether it works:**

- Before: `SELECT expired_at - connected_at FROM connection_expiries WHERE
  merchant='daraz'` (`backend/app/models.py:324-337`) gives today's session lifetimes.
- After: the same query for new rows. Longer lifetimes mean step 1 works.
- The log shows whether Daraz sends `lzd_sid`, `_tb_token_` or the anti-bot cookies back
  at all. If it never does, only the hourly check can help.

**Limit:** some anti-bot cookies may be set by JavaScript in the browser and never by a
response header **[unverified]**. The backend cannot refresh those.

### Step 2: hold posts during an expiry

Backend only. This reverses sprint 2 ticket 07 ("Skipped posts are not caught up later").

1. **Hold, don't skip.** While the connection is expired, a listened Daraz post is kept
   as waiting for that operator's connection, where today it is skipped
   (`pickups.py:406-418`).
2. **Repeat the alert.** Every few hours while expired, quiet at night, with the count:
   "Daraz connection expired. 14 posts are waiting." Today there is one alert
   (`expiry.py:134-160`).
3. **Release on reconnect.** When working cookies are saved, held posts go through the
   normal pipeline: convert, then review or auto-publish.
4. **Drop stale posts.** Posts older than a limit are not sent, and the bot reports both
   numbers: "Sent 11 held posts, dropped 3 that were too old."

**To decide:** the time limit (for example 12 hours), the reminder interval, and the
quiet hours.

### Step 3: the paste stays as the fallback

Nothing new is built. When a session still ends, cookies are exported and pasted into
the portal as today. With step 2 the paste also releases the held posts, and the bot
confirms it.

### One expiry, start to finish

| Time | What happens |
|---|---|
| 10:00 | Daraz ends the session |
| by 11:00 | The hourly check notices (today: up to 6 hours later). The bot alerts the operator |
| 11:00–15:00 | 14 Daraz posts arrive and are held. The bot reminds at 13:00 and 15:00 |
| 15:10 | New cookies are pasted in the portal |
| 15:11 | The bot says the connection works again. The 14 held posts are converted and sent on |

Today those 14 posts are skipped.

### Step 4, only if expiries stay frequent: log in inside the portal

Decide after a week or two of step 1's numbers.

The bot's alert carries a **Reconnect** link. The portal opens Daraz's login page in a
browser that runs on our server and is streamed to the operator's phone. The operator
logs in there, solving any captcha or OTP personally. The server takes the cookies from
that browser, and the bot confirms. The brief deferred this as "remote in-portal browser
login (noVNC)" (`docs/ecommerce-automation-saas-brief.md:46`).

- **For:** works in any phone browser, no password is stored or shared, no copy and
  paste, and the session is created on the server that later uses it.
- **Against:** a browser on the server does not fit Render's 512 MB plan
  (`docs/research/keep-awake-with-cron-job-org.md:65`), Daraz may be stricter with logins
  from a data-centre IP, and "Sign in with Google" may not work there. All
  **[unverified]**: a short spike must show that a person can log in this way and that
  the cookies convert links.

## Options ruled out

| Option | Why not |
|---|---|
| Official Daraz affiliate API | None found. Daraz's affiliate agreement mentions only a dashboard (<https://www.daraz.com.bd/daraz-affiliate-program/>) **[docs]**. The Daraz and Lazada Open Platforms authorize sellers' stores; their full API references need a developer login and were not read **[unverified]**. Still worth asking Daraz affiliate support in writing (`.scratch/sprint-1/issues/02-spike-daraz-link-generator.md`) |
| The portal or the bot reads the cookie | Impossible: a site cannot read another site's cookies, and `lzd_sid` is HttpOnly **[sample]** |
| Browser extension | Chrome on Android and iOS runs no extensions. Firefox for Android does ([MDN](https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/API/cookies)), but every operator would have to switch browsers. Safari on iOS does not give extensions HttpOnly cookies ([Apple forum](https://developer.apple.com/forums/thread/657931)) **[docs]** |
| Our own mobile app with an in-app login | Would work in principle, but Android and iOS releases cost too much (owner's decision) |
| The server logs in with a stored password | Daraz's login page loads Alibaba's anti-bot scripts **[observed]**, and solving their challenges automatically is bypassing bot detection. Daraz's Terms of Use, section 2.E, exclude robots (<https://www.daraz.com.bd/terms-of-use/>) **[docs]**. A leak would expose whole accounts, payout details included |
| One person logs in for the operators | Operators would share their Daraz logins (owner's decision). Using several accounts in one browser may also end the earlier sessions **[unverified]** |

## Not verified

- Why Daraz ends sessions: fixed lifetime, idle timeout, risk signal or rotation.
- Whether Daraz's JSON endpoints send refreshed cookies back in `Set-Cookie`, and which.
- What `subId-templates/list.json` answers for an **expired** session, as opposed to no
  session.
- Whether calls from a non-Bangladeshi server IP shorten the session.
- Whether a person can log in to Daraz through a server-hosted browser (step 4).
- Whether Daraz offers an affiliate API: only Daraz can answer.

## Sources

Repo: `backend/app/links/daraz.py`, `backend/app/links/cookies.py`,
`backend/app/links/conversion.py`, `backend/app/links/merchants.py:125-133`,
`backend/app/connections.py`, `backend/app/expiry.py`, `backend/app/config.py:143-147`,
`backend/app/tick.py`, `backend/app/review.py`, `backend/app/listener/pickups.py:406-418`,
`backend/app/models.py:324-337`, `backend/app/vault.py`,
`portal/src/DarazConnection.tsx`,
`.scratch/sprint-1/issues/02-spike-daraz-link-generator.md`,
`.scratch/sprint-2/issues/07-skip-while-merchant-expired.md`,
`docs/ecommerce-automation-saas-brief.md`, `docs/research/keep-awake-with-cron-job-org.md`.

External (fetched 2026-12-09):

- Daraz Terms of Use: <https://www.daraz.com.bd/terms-of-use/>
- Daraz Bangladesh Affiliate Agreement: <https://www.daraz.com.bd/daraz-affiliate-program/>
- Daraz login page (anonymous): <https://member.daraz.com.bd/user/login>
- Daraz Open Platform: <https://open.daraz.com/>
- Lazada Open Platform: <https://open.lazada.com/>
- MDN WebExtensions `cookies` API: <https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/API/cookies>
- Apple developer forums, Safari extension cookies: <https://developer.apple.com/forums/thread/657931>
