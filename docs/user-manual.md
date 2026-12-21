# User manual: onboarding the Telegram bot

This manual covers what works so far, through sprint 2 and the master channel. It has two
parts:

- **Part A, for the system owner:** create the bot and connect it to the system.
- **Part B, for the operator:** log in to the portal, set your master channel, forward
  posts to the bot, and have the system listen to channels for you.

When one person does both, follow Part A and then Part B.

## What works today

| You can… | Status |
| --- | --- |
| Log in to the portal with your Telegram account, see your name, and log out | Works |
| Set a private **master channel** where the bot posts every draft and you review it | Works in tests; the live check is master channel ticket 07 |
| Forward a post to the bot and get a **draft** in your master channel (text, formatting, links and a photo, video, animation, document or audio) | Works |
| Rely on the bot ignoring strangers: anyone who isn't an allowlisted operator gets no reply | Works |
| Convert Daraz links into your affiliate links | Works in tests; live conversion waits for ticket 02 to capture Daraz's real link generator request |
| Publish a draft to your destination channels with Publish / Reject buttons | Works |
| Edit a waiting draft's post in the master channel and have the edited version published | Works in tests; the live check is master channel ticket 07 |
| Get one alert in the operator chat when your Daraz connection expires | Works in tests; the live hourly check waits for ticket 02 to capture a real Daraz request for it |
| Forward albums (several photos in one post) and posts with buttons | Works |
| Connect a Telegram account as your **listener** and choose **listened channels**, so deal posts reach the bot without you forwarding them | Works in tests; the live check on always-on hosting is sprint 2 ticket 10 |
| Choose an **approval mode** per listened channel and for your own forwards: review each draft, or auto-publish clean ones | Works |
| Cap auto-publishing with an hourly **auto-publish limit**, and catch up on posts missed during a restart | Works |
| Have a listened post with the same products as one you published or rejected recently (a **duplicate**) wait for your decision instead of auto-publishing | Works in tests |
| Convert **Page links** (Daraz campaign and feature pages on `pages.daraz.com.bd`) into your affiliate links, like product links | Works in tests |
| Convert **Shop links** (a seller's shop on Daraz, `www.daraz.com.bd/shop/<name>`) into your affiliate links, like product links. The link you publish opens the shop's home page | Works in tests; forward one real shop link before relying on it |
| Remove **Freebie links** (Daraz's "help me get this for free" share page) from a post that also has a product or Page link, and hold its draft for you; skip a post with nothing else to convert, with a note in the master channel | Works in tests |
| Convert **Cartup** links (products, shops and campaign pages on `cartup.com`, and other affiliates' `cartup.trk2afse.com` links) into your Cartup short links, with your Cartup API key | Works in tests; connect Cartup and forward one real Cartup post before relying on it |
| Remove **Social links** (WhatsApp, YouTube, Facebook, Messenger, Instagram, TikTok and Telegram links, @mentions and email addresses) from every post, with their line when nothing else on it is a link; auto-publishing is not affected | Works in tests |

A draft's post in your master channel shows it exactly as it will be published, with your
affiliate links in it.

---

## Part A: system owner setup

You need Docker Desktop, a Telegram account, and a free [ngrok](https://ngrok.com/)
account. Run every command below from the `backend/` folder of the repository.

### A1. Create the bot

1. In Telegram, open a chat with **@BotFather** and send `/newbot`.
2. Choose a display name, such as "Deals Helper", and a username ending in `bot`, such
   as `my_deals_bot`.
3. BotFather replies with a **bot token**, which looks like `7712345678:AAH…`.

The token gives full control of the bot. Keep it only in `backend/.env`. Never paste it
into chats, tickets or commits. The system never writes it to its logs.

### A2. Fill in the settings

Copy `backend/.env.example` to `backend/.env` and set:

| Setting | Value |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | The token from A1 |
| `TELEGRAM_BOT_USERNAME` | The bot's username, without the `@` (e.g. `my_deals_bot`) |
| `TELEGRAM_WEBHOOK_SECRET` | Any long random string: `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `NGROK_AUTHTOKEN` | From the ngrok dashboard → **Your Authtoken** |
| `TICK_SECRET` | Any long random string, made the same way as the webhook secret. The hourly check (A6) sends it. |
| `CREDENTIALS_MASTER_KEY` | Encrypts operators' Daraz cookies, Cartup API keys and listener accounts: `python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"`. Changing it later means operators paste their cookies again and reconnect their listener account. |
| `LISTENER_COPY_PROTECTED` | Optional, `true` by default. Whether operators may switch on **Copy protected posts** (B7) for channels with "Restrict saving content". Set it to `false` and restart to stop all copying at once; each channel's choice is kept. |
| `TELEGRAM_API_ID`, `TELEGRAM_API_HASH` | Only for listening (B6). Create a Telegram application at <https://my.telegram.org> → **API development tools**, under your own account, and copy its ID and hash. One application serves every operator. Without them, operators can't connect a listener account. |

### A3. Start the system

```sh
docker compose --profile tunnel up -d
docker compose logs telegram-webhook | tail -1
```

The second command should print `Webhook set to https://<something>.ngrok-free.dev/telegram/webhook`.
That `https://…` address is the system's **public address**; the steps below call it
`<public address>`. You can also see it at <http://localhost:4040>.

### A4. Register the login domain

The portal's "Log in with Telegram" button only works on a domain registered for the bot.
Anywhere else, Telegram's login popup says "Bot domain invalid".

1. In **@BotFather**, send `/setdomain` and choose your bot.
2. Send the public address's host, without `https://`, e.g. `something.ngrok-free.dev`.

A bot has one login domain at a time. When the system moves to its real hosting
(ticket 12), you'll repeat this with the new domain.

### A5. Allow an operator

Only allowlisted Telegram accounts can log in or use the bot. A new operator asks for
access on the portal's login page: they get their numeric Telegram ID from
**@userinfobot**, paste it under **New here? Request access**, and the bot sends you a
message with the ID and **Approve** / **Decline** buttons. Only your account can press
them. For that, set `OWNER_TELEGRAM_ID` in
`backend/.env` to your own Telegram ID (and have started a chat with the bot). Without it,
`docker compose exec backend python -m app.cli access-requests` lists the requests.

The ID is typed by whoever filled in the form, not proven, so approve only IDs you can
match to the person. Then run:

```sh
docker compose exec backend python -m app.cli allowlist --telegram-id <their ID>
```

Allowlisting doesn't create the operator account yet: their first portal login does
(Part B). Until then, the bot ignores them too.

### A6. Schedule the hourly connection check

Every hour the system checks each operator's Daraz and Cartup connections. The check keeps the
Daraz login in use, so it is less likely to end, and an expired one is noticed before a
forward needs it. A free [cron-job.org](https://cron-job.org/) job
starts the check by calling the system's `/tick` address.

1. Sign up at cron-job.org and click **Create cronjob**.
2. **URL:** `<public address>/tick`.
3. **Execution schedule:** every hour (for example, custom: minute `0`, every hour).
4. Under **Advanced**:
   - **Request method:** `POST`.
   - **Headers:** add `X-Tick-Secret` with the `TICK_SECRET` value from `backend/.env`.
     While the system runs on ngrok, also add `ngrok-skip-browser-warning` with the
     value `1`.
5. Save, then click **Test run**. The response should be `200` with `{"ok":true}`. A
   `401` means the header doesn't match `TICK_SECRET`.

Treat the job like the settings file: the header holds a secret.

---

## Part B: operator guide

### B1. Log in to the portal

1. Open `<public address>` in your browser. ngrok's free plan first shows a "You are
   about to visit…" page; click **Visit Site**.
2. Click **Log in with Telegram** and confirm in the Telegram popup or app. Allow the bot
   to message you when asked: it sends your alerts that way.
3. The portal shows **Logged in as \<your name\>**.

Your session lasts 30 days, and closing the browser doesn't end it. Click **Log out**
to end it, for example on a shared computer.

The switch at the top (sun, screen, moon) picks a light, system or dark theme. **System**
follows your device's setting, and the browser remembers your choice.

Your first login also **links you to the bot**. Until you've logged in once, the bot
ignores your messages.

### B2. Set your master channel

Your **master channel** is a private Telegram channel of your own. The bot posts every
draft there, and that is where you review it. Nothing reaches your destination channels
without passing through it. You need one before anything else works: without it your
drafts wait (see "When drafts are waiting" below).

1. In Telegram, create a **private** channel, for example "Deals staging". Only you, and
   anyone you trust to publish, should be in it: everyone in it sees every draft, reviewed
   or not, and can press its buttons (B5).
2. Add the bot to the channel as an **admin** with **Post messages**.
3. In the portal, under **Master channel**, enter the channel's chat ID (such as
   `-1001234567890`) and click **Set master channel**. A private channel has no
   @username; its chat ID is the number after `-100` in the link of any of its posts
   (`t.me/c/1234567890/5` → `-1001234567890`).
4. The card shows the channel with status **OK**.

The master channel has to be private: a public channel (one with an @username) is
refused, because anyone could read your drafts there. It can't be one of your destination
channels, and it can't be a channel you listen to (B7). You have one at a time: **Replace** swaps it for another channel, and
drafts already posted in the old one stay there and can still be decided there.

**Who can do what there.** Anyone in the channel can read the drafts. Only you can press
the buttons: a press by anyone else is refused. Anyone you give the admin right **Edit
messages of others** can edit a waiting draft's post, and the edit is what gets published
(B5).

**When drafts are waiting.** If you have no master channel, the bot can no longer post
in it (it was removed, or lost **Post messages**), or it was found to have been made
public, drafts are **held**: converted and
kept, with nothing shown anywhere. The bot sends you **one alert** in the operator chat,
"⚠ Drafts are waiting: …", and the Master channel card says how many are waiting.

- No master channel: set one (steps 1–3).
- The bot can't post in it: make the bot an admin with **Post messages** again, then
  click **Re-verify** in the card. The system also looks again by itself at each scheduled
  check (A6: every hour).
- The card says **Public**: in Telegram, set the channel's type back to **Private**, then
  click **Re-verify**. The system notices a channel made public only when it is
  re-verified, so keep the channel private from the start.

Once it works, the held drafts are posted in order and you review them as usual. Drafts
older than your **catch-up window** (B8; 30 minutes to start with) are skipped, and one
line tells you how many: "Your master channel is working again; skipped 3 drafts held
longer than 30 min." The age counts from when the post was forwarded or picked up.

### B3. Forward a post to the bot

1. In Telegram, open the bot and press **Start**. The bot doesn't reply to `/start`; it
   only reacts to forwarded posts.
2. In a channel or group (a **source channel**), long-press a post → **Forward** → choose
   the bot.
3. The bot doesn't answer in your chat with it. In your **master channel** (B2),
   **Converting…** appears at once. Within a few seconds it makes way for the **draft**:
   the same text, formatting and media, with every Daraz and Cartup link (shown in the text, behind
   text, or in a button) replaced by your affiliate link, at the same place, exactly as
   it would be published. Under it comes the **review summary** (B5). When many posts
   arrive at once, such as at the start of a campaign, **Converting…** is left out and
   the drafts appear one after another, about 7 to 10 a minute (B9).

If you set **Posts you forward by hand** to *Auto-publish when clean* (B8), a clean draft
doesn't wait for you: it is posted in the master channel and published at once, with a
result line under it.

What the bot does with other messages:

| You send | The bot |
| --- | --- |
| A forwarded text post, or one with a photo, video, animation, document or audio | Posts the draft in your master channel |
| A typed message or a command (not a forward) | Ignores it |
| A forwarded sticker, voice note, video note or poll | Ignores it (not supported yet) |
| A forward from a channel with "Restrict saving content" on | Telegram doesn't allow forwarding it. Such a channel is reached by listening to it with **Copy protected posts** on (B7). |

Forwarding the same post again on purpose (a **re-forward**) creates a new draft.

### B4. Connect Daraz

The system makes affiliate links through your Daraz affiliate dashboard, logged in as
you. To give it that access:

1. Install the **Cookie-Editor** browser extension.
2. Log in to `adsense.daraz.com.bd`. With that tab open, click Cookie-Editor →
   **Export** → **JSON** (this copies the cookies).
3. In the portal, under **Daraz connection**, paste them and click **Save cookies**. The
   status becomes **Active**.
4. Click **Test connection**: the portal shows an affiliate link Daraz made for a test
   product.

The cookies are stored encrypted and are never shown again, not even to you.
**Disconnect & wipe** deletes them: the portal asks once more, and you click
**Disconnect & wipe** again to confirm.

When Daraz logs you out, the status turns **Expired** and the bot sends you **one alert**
in the operator chat: "⚠ Your Daraz connection has expired…". The system finds this out
through its hourly check, or as soon as a forward or **Test connection** runs into it.
Until you paste fresh cookies, Daraz links fail with "connection expired" without asking
Daraz, and no further alerts come. Log in to `adsense.daraz.com.bd` again and paste fresh
cookies (steps 2–3): the status becomes **Active**, and a later expiry alerts you again.
The portal shows when the connection was last checked and when it was found expired.

Treat the exported cookies like your password: they let anyone holding them act as you in
the dashboard. Paste them only into the portal.

### B4b. Connect Cartup

Cartup's affiliate program runs on `cartup.affise.com`. The system makes your Cartup short
links with your **API key**: there are no cookies, and nothing to renew.

1. Log in to `cartup.affise.com`, open your **profile** (your name, top right) and choose
   the **Security** tab. Copy the **API-key** shown there (32 letters and digits). Don't
   press **Regenerate API-key**: it replaces the key, and the old one stops working.
   The **API** item in the menu is Affise's documentation, not your key.
2. In the portal, under **Cartup connection**, paste it and click **Save API key**. The
   system asks Cartup whose key it is and which offer you promote. The status becomes
   **Active**.
3. Click **Test connection**: the portal shows a short link Cartup made for a test product.

The portal refuses a key Cartup doesn't know, and an account that has no live offer or
more than one. The key is stored encrypted and is never shown again. **Disconnect & wipe**
deletes it.

A Cartup link in a post becomes a link like `https://cartup.trk2afse.com/UKvAE0`. Products
(`cartup.com/product/…`), shops (`cartup.com/shop/…`), campaign pages
(`cartup.com/sl-dpb/…`) and dashboard pages (`cartup.com/dashboard/…`) are converted; another affiliate's `cartup.trk2afse.com` link is
followed to its page first. Other Cartup pages are published as they are.

Until you connect Cartup, every Cartup link fails with "Cartup isn't connected. Paste your
API key in the portal.", so the draft waits for you.

If Cartup stops accepting the key (you regenerated it, say), the status turns **Expired**
and the bot sends one alert: "⚠ Your Cartup connection has expired… Cartup refused the API
key." Copy the key from Profile → Security again and paste it.

Treat the API key like your password: it reads your Cartup affiliate account. Paste it only
into the portal.

### B5. Review a draft

You review a draft where it is posted, in your master channel. The review summary under
the post lists its Daraz and Cartup links and says how converting them went:

| The summary says | Buttons | What happens |
| --- | --- | --- |
| `Daraz ×2 ✓` | **Publish now**, **Reject** | Every Daraz link is your affiliate link. A post with Cartup links has a `Cartup ×…` part of its own. |
| `⚠ 1 of 2 links failed: <reason>` | **Retry**, **Publish anyway**, **Reject** | Failed links show their clean URL (tracking and other affiliates' codes removed), which earns nothing. **Retry** converts only the failed links again, after you've fixed the cause (for example pasted fresh cookies, B4, or your Cartup API key, B4b); the post and summary update in place. **Publish anyway** publishes them with the clean URL. |
| `ℹ No Daraz or Cartup links found — publishing earns nothing` | **Publish now**, **Reject** | The post is published as it is. |

While publishing, the summary shows progress, and then the result for each destination
channel (`✓` sent, `✗` failed with the reason, `?` may have gone out: check the channel).
**Reject** changes it to "Rejected". Either way the post stays in the master channel with
its outcome, so the channel is a record of what came in and what happened to it.

The buttons work for **anyone in the master channel**, from any Telegram account, not
only the one you log in to the portal with. Whoever presses, the draft is published to
your destination channels.

**Editing a draft before you publish it.** While a draft waits for your decision, you can
edit its post in the master channel, as you edit any channel post in Telegram: the text
or caption, its formatting, or replace the photo or video. The edited post is what gets
published.

1. Edit the post in the master channel.
2. Wait for the summary under it to change to "✏️ Edited by hand: it will be published
   exactly as it is now." That line means the system has your edit. If you press
   **Publish now** before it appears, the version before the edit may go out.
3. Press **Publish now**.

What to know about editing:

- **Exactly as written.** Nothing is converted again. A link you paste in goes out as
  pasted, so paste an affiliate link if it should earn. A failed link you leave in the
  post goes out as it stands.
- **Failed links.** Once you edit a draft, **Retry** and **Publish anyway** are replaced
  by **Publish now** and **Reject**: you have taken over the post. This is a way to fix a
  link that keeps failing, by pasting a working one or deleting it.
- **Albums.** Each photo or video of an album can be replaced on its own. The album's
  caption is the first item's; a caption added to another item is not published.
- **Buttons.** A post's link buttons can't be edited in Telegram and go out as converted.
- **Deleting is not rejecting.** Telegram doesn't tell the bot when a post is deleted. If
  you delete a draft's post, or one item of an album, the draft still has it. Use
  **Reject** to drop a draft.
- **Only while it waits.** An edit after the draft is published or rejected changes
  nothing. An auto-published draft leaves the master channel within seconds, so it can't
  be edited.
- **Anyone with edit rights can edit.** Telegram doesn't say who edited a post, so an
  admin you gave **Edit messages of others** can change a waiting draft. Publishing still
  takes your own press.

Each product's affiliate link is kept for 7 days and reused, so forwarding the same
product again doesn't ask the merchant again. Calls to Daraz, and to Cartup, are spaced 1–2 seconds apart, so a
post with many new products takes a few seconds longer.

### B6. Connect a listener account

Listening lets the system pick up deal posts for you. You connect a Telegram account, the
**listener**, and the system reads the channels that account is in and forwards their deal
posts to the bot, as if you had forwarded them yourself.

**Use a spare Telegram account if you can.** The system acts as this account around the
clock, and Telegram may limit or ban accounts that behave like bots. A spare number keeps
your personal account safe. The spare account must be a member of the channels you want
to listen to. Your own account works too; the system then tells its own forwards from
the ones you make by hand.

1. In the portal, find the **Listener** card and enter the account's phone number in
   international format, such as `+8801XXXXXXXXX`.
2. Telegram sends that account a login code. Enter it in the portal.
3. If the account has two-step verification, enter its password.
4. The status becomes **Active**, and the card shows the account, when it was connected
   and when it last received a post.

Finish the three steps within 10 minutes, or start again from the phone number. One
Telegram account can be the listener of one operator only, and it can't be another
operator's own login account.

The account's login is stored encrypted and is never shown again. **Disconnect & wipe**
logs the account out of Telegram and deletes it from the system; the portal asks once
more before it does.

Nothing is forwarded until you switch listening on for a channel (B7).

**When the listener stops working.** If Telegram ends the account's login (you removed
it under Telegram's **Devices**, or Telegram limited or banned the account), the status
turns **Expired** and the bot sends you **one alert** in the operator chat: "Your listener
connection (…) stopped working: … Reconnect it in the portal → Listener." Log in again
in the Listener card (steps 1–3) and listening resumes. A dropped network connection is
not an expiry: the listener reconnects on its own.

### B7. Choose listened channels

Once the listener is connected, the Listener card lists **the channels and groups that
account is in**. Private chats, your own destination channels and your master channel are
never listed.
Joined a new channel in Telegram? Click **Refresh**.

Each row shows:

| On the row | Meaning |
| --- | --- |
| **Owner** / **Guest** | Whether the listener account created the chat, or is a member or admin of it. |
| **Group** | The chat is a group, not a channel. Groups can be listened to as well. |
| **Not joined** | The account has left this chat. It can't be listened to until the account joins again. |
| **Protected** | The chat's owner has switched on Telegram's "Restrict saving content", so its posts can't be forwarded. See "Protected channels" below. |
| The switch | Listening on or off for this chat. |
| The dropdown | The chat's **approval mode** (B8). A chat starts at *Manual*. |

When listening is on for a chat:

- Only posts with a Daraz or Cartup link are forwarded to the bot. Everything else is left alone,
  and so are the bot's own posts.
- Listening starts with the next post. Older posts are not picked up.
- Each picked-up post becomes a draft, as in B3. Its review summary starts with
  **From \<channel\>**, so you can tell it from a post you forwarded yourself.
- The listener forwards the post into its own chat with the bot and removes that copy
  once the bot has it. Drafts go to your master channel, and alerts to *your* chat with
  the bot.
- An album is picked up as one draft.

A destination channel can't be a listened channel (registering one as a destination
switches its listening off), and neither can your master channel, so the system never
republishes its own posts.

#### Protected channels

A channel whose owner has switched on "Restrict saving content" is marked **Protected**.
Telegram lets nobody forward its posts, so listening alone picks nothing up from it. Under
a protected channel there is a second switch, **Copy protected posts**, which is off until
you turn it on for that channel.

With it on, the listener account sends the bot a **copy** of each post in place of a
forward: the same text, formatting, photos, videos, album and link buttons, sent as a new
message. From there the post is a draft like any other, with the channel's approval mode.

Before you switch it on:

- The channel's owner chose to restrict copying, and this goes against that choice. It
  puts the listener account at more risk of being limited or banned by Telegram. Use a
  spare account as the listener (B6), not your personal one.
- A copy is slower than a forward, because the account downloads each file and sends it
  again. During a campaign, a protected channel's posts hold up the others behind them.

What a copy does not carry:

| In the post | What happens |
| --- | --- |
| A file over 50 MB | The post is skipped. |
| Text longer than the listener account may send (a Premium channel's long caption) | The post is skipped. |
| Custom emoji | They arrive as ordinary emoji. |
| Telegram refuses the copy, or doesn't answer three times in a row | The post is skipped. |

Every skipped post leaves a line in your master channel saying which channel it came from
and why, so nothing is lost without you knowing.

When a channel you listen to **becomes** protected, its posts stop being picked up and the
bot tells you once in your chat with it. Nothing is copied until you switch **Copy
protected posts** on for that channel. When a channel stops being protected, its posts are
forwarded again without any change from you.

You can't send a single post of a protected channel to the bot by hand.

### B8. Approval modes and publishing settings

An **approval mode** decides what happens to a draft once its links are converted:

| Mode | What happens |
| --- | --- |
| **Manual** | The draft is posted in your master channel with the review summary, and you decide with the buttons (B5). |
| **Auto-publish when clean** | A **clean draft** is posted in your master channel and published to all your destination channels at once, with a result line under it and no buttons. Anything else waits for your review, as in Manual. |

A draft is **clean** when none of its Daraz or Cartup links failed, its text fits Telegram's
limit (1,024 characters for a post with a photo or video, 4,096 without), and it is not
a duplicate (below). An auto draft also waits for review when you have no destination
channel yet.

There are two places to set a mode, and they cover different posts:

- **Each listened channel** has its own mode, in its row of the Listener card. It covers
  posts picked up from that channel.
- **Posts you forward by hand**, in the **Publishing settings** card, covers only your
  own forwards. It is not a default for listened channels: a newly listed channel starts
  at *Manual* whatever this is set to.

The **Publishing settings** card also has:

| Setting | Meaning |
| --- | --- |
| **Catch-up window (minutes)** | After a restart, the listener picks up the posts it missed in each listened channel, but only those at most this old. 1–1440, 30 to start with. |
| **Auto-publish limit (per hour)** | At most this many drafts auto-publish in any hour. Over it, drafts wait for your review, with a note saying so. 1–10000, 200 to start with; leave it empty for no limit. |
| **Duplicate window (hours)** | How long after a post is published or rejected a copy of it counts as a duplicate (below). 1–168, 24 to start with; leave it empty to switch the check off. |

**Duplicates.** Source channels copy each other, and some repeat their own posts. A post
picked up from a listened channel is a **duplicate** when it links to exactly the same
products as another post that was published or rejected within the duplicate window,
whatever the wording and whoever's affiliate link it carried. A duplicate is posted in
your master channel like any draft, but it never auto-publishes: its review summary
starts with a line such as `Same products as a post from Deals BD, published at 10:05`,
and you press **Publish now** or **Reject**.

- Only a decision blocks a copy. A post that is still waiting in your master channel
  blocks nothing, however long it has waited: if the same products then arrive from a
  channel set to **Auto-publish when clean**, that copy is published. So a deal you
  left waiting from a Manual channel can go out from an Auto channel before you decide
  on it. Reject it if you don't want it.
- When a post is published or rejected, every other draft with the same products that
  is still waiting gets the line, whether it arrived before or after, and keeps its
  buttons. The line is a warning, not a lock: **Publish now** still publishes.
- The line names the most recent decision on those products: `published`, `published
  to some channels`, `possibly published` or `rejected`, with the time. While that post
  is still going out it reads `being published now`, and then shows the result.
- When several copies are ready to auto-publish at the same moment, one is published
  and the others wait with the line.
- Posts you forward by hand are never held as duplicates, even on Auto. A listened post
  with the same products as a forward you published or rejected is. A forward of yours
  that is still waiting gets the line like any other waiting draft.
- The products must match exactly. One product posted alone is not a duplicate of a
  list that included it. A shop or campaign page beside a product doesn't count: a
  product posted with one is a duplicate of the same product posted alone.
- A post with no product link (shops and campaign pages only) is compared on those: it
  is a duplicate of a post with exactly the same shops and campaign pages and no
  product. Its line also starts `Same products as`. This holds for Daraz and Cartup
  alike.
- A post that failed to publish everywhere doesn't count: the line it put on other
  drafts is removed, they stay in review, and the next copy runs as normal.
- The window runs from the decision, not from when the post arrived, and a copy that
  you publish or reject starts it again. A copy you leave waiting does not. A product
  that a channel reposts more often than the window auto-publishes once and then waits
  every time. Publish those by hand when you want them repeated, or shorten the window.
- A change to the window applies from then on. Drafts already in your master channel
  keep their buttons; with the window switched off, their lines are left as they are.

**What the bot's lines mean.** Under a post in the master channel:

| The line says | Meaning |
| --- | --- |
| `Publishing to 4 channels…` | The draft is being published. |
| `✅ Auto-published <first line of the post> from <channel> → 4/4 channels` | A clean draft was auto-published to every destination channel. "from your forward" means you forwarded it yourself. |
| A result with `✓`, `✗` or `?` per channel | A draft did not reach every channel. `?` means the post may have gone out; check the channel. |
| A review summary starting `Auto-publish limit reached (200/h)` | The hourly limit was reached, so this draft waits for your review. |
| A review summary starting `Same products as a post from <channel>, …` (or `as your forward`) | A post with the same products was published or rejected within your duplicate window (a duplicate, or a draft that was already waiting then). Publish it or reject it. |
| `🎁 Skipped a post from <channel>: it has only a Freebie link.` (or `a post you forwarded`), in the master channel | The post links to Daraz's page for sharing someone's freebie task and has no product or Page link to convert, so no draft was made of it. For a public channel the note links to the post. |
| `Skipped a post from <channel>: nothing is left once its links are removed.` (or `a post you forwarded`), in the master channel | The post had only social media links, @mentions or email addresses (or links back to its source channel) and no photo or video, so once they were taken out there was nothing to publish. |
| A review summary with `Removed 2 social media links, 1 @mention and 1 email address.` (only the kinds removed) | Links to WhatsApp (`wa.me`, `whatsapp.com`), YouTube (`youtube.com`, `youtu.be`), Facebook (`facebook.com`, `fb.com`, `fb.watch`, `fb.me`), Messenger (`m.me`, `messenger.com`), Instagram (`instagram.com`, `instagr.am`, `ig.me`), TikTok (`tiktok.com`) or Telegram (`t.me`, `telegram.me`, including invites like `t.me/+…`), @mentions such as `@some_page_name`, and email addresses of any domain were taken out, whether shown or hidden behind text (such as "ভিডিও দেখুন"), each with its line when no other link was on that line. A line that also has a product link keeps the product link. This does not hold the draft: in auto mode it publishes as usual. |
| A review summary with `🎁 Removed 1 Freebie link: check the text around it. Waits for you to publish.` | The post's Freebie link was taken out and its product links kept. The words around the link stay, so read the post before you publish it: edit it in the master channel if a line no longer makes sense. It is never auto-published. |
| `✏️ Edited by hand: it will be published exactly as it is now.` | Someone edited the post, and the system has the edit (B5). |

With the master channel muted in Telegram, an auto-published post doesn't notify you.

In the operator chat (your chat with the bot), which now only gets alerts and notes:

| The bot says | Meaning |
| --- | --- |
| `⚠ Drafts are waiting: …` | You have no master channel, the bot can't post in it, or it was made public (B2). |
| `Your master channel is working again; skipped 3 drafts held longer than 30 min.` | Held drafts older than the catch-up window were not posted (B2). |
| `Listener was offline about 2 h; skipped 3 posts older than 30 min.` | After a restart, some missed deal posts were older than the catch-up window and were not picked up. |
| `Telegram slowed your listener account down; skipped 3 posts that waited more than 30 min.` | So many posts arrived at once that Telegram made your listener account wait. Posts still waiting after the catch-up window were not picked up. |
| `Skipped 3 Daraz posts from listened channels while your Daraz connection was expired.` | While Daraz was expired (B4), listened Daraz posts were skipped instead of becoming drafts with failed links. You get this once Daraz works again. The same goes for Cartup (B4b). A post with links of both is skipped only while both are expired. |

### B9. When many posts arrive at once

At the start of a campaign every listened channel posts within minutes. The drafts then
take their turn, and three limits decide how fast they appear and go out:

- **Your master channel (B2) shows about 7 to 10 drafts a minute.** Telegram limits how
  many messages a bot may post in one channel, and each draft is two or three. The rest
  wait their turn. **Converting…** is left out meanwhile.
- **Each destination channel gets at most 20 posts a minute**, for the same reason. An
  album counts once per photo.
- **Daraz (B4) and Cartup (B4b) are each asked for one new link every second or two**, so that your affiliate
  account looks like a person working. A product you converted in the last week needs no
  asking.

An auto-published post (B8) is not held up by a full master channel: it goes to your
destination channels once its links are ready, and appears in the master channel when
there is room. Pressing a button is answered at once, however much is waiting.

Two things can still keep a post from becoming a draft, and you are told of both: your
auto-publish limit for the hour (B8) sends the rest to review, and a post that Telegram
made your listener account wait for longer than your catch-up window (B8) is skipped.

### B10. If the bot doesn't reply

| Symptom | Likely cause and fix |
| --- | --- |
| Nothing appears in the master channel, and the bot says "⚠ Drafts are waiting" | You have no master channel, the bot can't post in it, or it was made public. Follow B2, "When drafts are waiting". |
| Nothing appears anywhere | You haven't logged in to the portal yet (B1), or you aren't allowlisted (A5). |
| Nothing appears, and you're logged in with a working master channel | The system may be stopped, or its public address may have changed. The system owner runs A3 again and checks `docker compose logs backend`. |
| The first draft after a while is slow | The system was waking up. Telegram keeps retrying, so the forward isn't lost. |
| You edited a post, but the old version was published | **Publish now** was pressed before "Edited by hand" appeared, or the bot's webhook was registered before edits were supported (the system owner runs A3 again, or `set-webhook`). |
| Someone else in the master channel published or rejected a draft | The buttons work for everyone in the master channel. Remove anyone who shouldn't publish from the channel. |
| The portal says "This Telegram account isn't allowed to use the portal yet" | Request access on the login page, then log in again once the system owner approves it (A5). |
| The Telegram login popup says "Bot domain invalid" | The login domain isn't registered, or doesn't match the address you opened. The system owner does A4. |
| The portal says "The Telegram login couldn't be verified" | Try again. Each login can only be used once and must be completed within an hour. |
| Every Daraz link fails with "connection expired" | Your Daraz connection expired. Paste fresh cookies (B4), then press **Retry**. |
| Every Cartup link fails with "connection expired" or "Cartup isn't connected" | Paste your Cartup API key (B4b), then press **Retry**. |
| The Listener card says the server can't connect Telegram accounts yet | The system owner hasn't set `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` (A2). |
| The Listener card says the account belongs to another operator | That Telegram account is already someone's listener or their own login. Connect a different one. |
| A listened channel's posts don't arrive | Check that the switch is on, that the post has a Daraz or Cartup link, and that the Listener status is **Active** with a recent **Last post received**. A channel marked **Protected** is picked up only with **Copy protected posts** on (B7). |
| A listened channel set to Auto still asks for review | The draft wasn't clean (a failed link, text too long, or a duplicate), you have no destination channel, or the auto-publish limit was reached (B8). |

---

## Looking after the bot (system owner)

**Removing an operator:**

```sh
docker compose exec backend python -m app.cli allowlist --telegram-id <their ID> --remove
```

Their portal sessions stop working immediately and the bot ignores them. Their data is
kept, so allowlisting them again restores access.

**If the bot token may have leaked**, for example if it appeared in a chat, a screenshot
or a log:

1. In **@BotFather**: `/revoke` → choose the bot. The old token stops working immediately.
2. Put the new token in `backend/.env` as `TELEGRAM_BOT_TOKEN`.
3. Run `docker compose --profile tunnel up -d`. This restarts the system with the new token
   and registers the webhook again.

**After changing `backend/.env`**, always run `docker compose --profile tunnel up -d`.
`docker compose restart` keeps the old settings.

**If the public address changes** (it stays the same on most ngrok accounts): run A3
again to register the webhook, then A4 with the new domain, and change the cron-job.org
job's URL (A6).

**Checking on the system:** open `<public address>/health`. It shows whether the database
is reachable and each operator's Daraz and Cartup connection status (`active`, `expired` or
`not_connected`), with when it was last checked and found expired. It also lists each
operator's listener status, with when it last received a post and when it expired, and
`listening`: whether it is connected to Telegram right now, and each operator's master
channel status. `active` with `listening: false`
for more than a few minutes means posts aren't being picked up.
What it shows about connections and master channels can be up to 30 seconds old;
whether the database is reachable and whether a listener is listening are as of now.

**Stopping the system:** `docker compose --profile tunnel down`. The database is kept.
Adding `-v` wipes it, after which every operator must be allowlisted again (A5) and log
in once (B1).

For developer details (tests, logs, architecture), see [`backend/README.md`](../backend/README.md).
