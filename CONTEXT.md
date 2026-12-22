# Affiliate Post Automation

Turns deal posts that the operator finds on Telegram, or that their listener connection picks up, into posts carrying the operator's own affiliate links. Each one is posted to the operator's master channel, and from there published to their destination channels, after the operator's review or automatically.

## Language

### Getting posts in

**Operator**:
A person who uses the system with their own affiliate accounts and destination channels: they forward posts, choose listened channels, and review drafts in their master channel. There is one operator today; later there will be many, each seeing only their own data.
_Avoid_: User, admin, customer, tenant

**Forwarded post**:
A Telegram post that reaches the bot: forwarded by the operator, or forwarded by their **Listener connection**, or sent by it as a **Copy** when the post is in a **Protected channel**. It is the only way content enters the system. "Forwarded by hand" always means by the operator.
_Avoid_: Ingested message, source post, scraped post

**Album**:
Several photos or videos posted together, which Telegram delivers as one message per item sharing a media group ID. A forwarded album becomes one draft once its parts stop arriving, and is published as one media group.
_Avoid_: Gallery, media group (that is Telegram's name for how it is sent)

**Operator chat**:
The private Telegram chat between the operator and the bot. Posts are forwarded into it, and alerts and catch-up notes arrive in it. Drafts are not shown in it: review happens in the **Master channel**.
_Avoid_: Notification chat, DM

**Source channel**:
Any third-party Telegram channel or group the operator finds deals in. The system reads it only when the operator has made it a **Listened channel**.
_Avoid_: Master channel (until ADR-0006 this was its name; a **Master channel** is now the operator's own staging channel)

**Listener connection**:
An operator's own Telegram account, connected in the portal, that the system uses to read **Listened channels** and forward their posts to the bot (or send a **Copy** of them, from a **Protected channel**). It can expire, like a **Merchant connection**.
_Avoid_: User session, Telethon session, userbot

**Listened channel**:
A **Source channel** the operator has switched listening on for. Posts in it with a link of an enabled **Merchant** are forwarded to the bot automatically. It has its own **Approval mode**, and a *Follow edits and deletions* switch (on by default) that decides whether its posts become **Followed posts**. The portal marks each chat the **Listener connection** is in as *Owner* (its account created the chat) or *Guest* (any other member, admins included).
_Avoid_: Rule, subscription

**Protected channel**:
A **Source channel** whose owner has switched on Telegram's "Restrict saving content", so that nobody can forward its posts. The portal marks it *Protected*. As a **Listened channel** it is picked up only while its *Copy protected posts* switch is on, which is off until the operator turns it on for that channel: a Listened channel that becomes protected stops being picked up, with one alert in the **Operator chat**, and one that stops being protected is forwarded from again. The operator cannot forward its posts by hand. The system owner can switch copying off for every operator. See ADR-0013.
_Avoid_: Restricted channel, private channel (a private channel is one without a public link), noforwards

**Copy**:
What the **Listener connection** sends the bot in place of a forward, for a post in a **Protected channel** whose *Copy protected posts* switch is on: the same text, media and URL buttons, sent as a new message. From the bot on it is a **Forwarded post** like any other, with the same **Approval mode**, **Duplicate** check and following. A post arrives whole or not at all: one with a file over 50 MB, with text longer than the listener account may send, or that still fails after three attempts is skipped, with a note in the **Master channel** saying from where and why. Custom emoji arrive as standard emoji.
_Avoid_: Clone, repost, re-upload, mirror

### Links

**Merchant**:
An e-commerce platform with an affiliate program whose links the system converts: Daraz or Cartup.
_Avoid_: Shop, store, platform

**Merchant adapter**:
The part of the system that knows how to recognize, clean, and convert one merchant's links.

**Product key**:
A merchant-qualified identifier of what a link points to: a product, e.g. `daraz:123456:789` or `cartup:mug_free_seylon_family_blend_tea_400g` (Cartup names a product by its slug), a page (see **Page link**), e.g. `daraz:page:/lazada/channel/bd/electronics-2024/electroSpace` or `cartup:page:/sl-dpb/mega/mega-16-off-voucher`, or a shop (see **Shop link**), e.g. `daraz:shop:jamunaelectronics` or `cartup:shop:tenda_official`.

**Page link**:
A link to one of a merchant's campaign or feature pages, not to a product: for Daraz, a page on `pages.daraz.com.bd`, which its `wh_pid` parameter names; for Cartup, a page under `cartup.com/sl-dpb/` or `cartup.com/dashboard/`. It is converted into an **Affiliate link** like a product link, and one that can't be is a **Failed link**. Its **Clean URL** keeps the page and how it is displayed, without tracking. A page is not a product: a Page link beside a product does not count when spotting a **Duplicate**, and a post with no product is compared on its pages and shops. A **Freebie link** is not a Page link.
_Avoid_: Campaign link, landing page

**Shop link**:
A link to one seller's shop on a merchant, not to a product: for Daraz, `www.daraz.com.bd/shop/<name>`; for Cartup, `cartup.com/shop/<name>`. It is converted into an **Affiliate link** like a product link, and one that can't be is a **Failed link**. Its **Clean URL** is the shop's home page and nothing else: tracking is dropped, and so is a tab or section of the shop the link pointed into. A Daraz shop is one shop however its name is capitalised; a Cartup shop's name is kept as written. A shop is not a product: a Shop link beside a product does not count when spotting a **Duplicate**, and a post with no product is compared on its pages and shops. A path deeper than the shop's home, and Daraz's search, category and brand pages, are not Shop links: they are Daraz links that name nothing to convert, published as they are.
_Avoid_: Store link, seller link, merchant link (a **Merchant** is Daraz itself)

**Affiliate link**:
A merchant link that credits the operator for purchases.

**Clean URL**:
The URL of a merchant's product, of a page (see **Page link**) or of a shop (see **Shop link**), with every tracking and affiliate parameter removed, so that it credits nobody.

**Other link**:
Any link in a forwarded post that does not belong to a merchant enabled for the operator, such as other shops, and that is not a **Social link**. It is published as it is.

**Social link**:
A way to reach someone outside the post: a link to WhatsApp (a chat, group or channel: `wa.me`, `whatsapp.com`), YouTube (`youtube.com`, `youtu.be`), Facebook (`facebook.com`, `fb.com`, `fb.watch`, `fb.me`), Messenger (`m.me`, `messenger.com`), Instagram (`instagram.com`, `instagr.am`, `ig.me`) TikTok (`tiktok.com`) or Telegram (`t.me`, `telegram.me`, `telegram.dog`, `tg://`: invites, channels, groups, posts and bots), in sight, behind text or where a short link led; an @mention Telegram marks as one (text is never searched for `@`); or an email address, whatever its domain (shown, or a `mailto:` link). Facebook's wrapper for links leading off Facebook (`l.facebook.com`, `lm.facebook.com`) is not one: where it leads decides. It is taken out of every post, with its line when no other link is on it, and the **Review summary** says how many of each kind (social media links, @mentions, email addresses). It does not change whether a draft is a **Clean draft**. A post with no text or media left once its links are taken out is skipped, with a note in the **Master channel**. The list is fixed, not a setting, and has no exception for the operator's own channels. A link or mention of the post's own source channel is not counted as one, but is taken out the same way, line and all.
_Avoid_: Promo link, blocked link, banned link

**Failed link**:
A merchant link the system could not turn into an affiliate link. The operator can retry it, publish with its clean URL, or reject the draft.

**Freebie link**:
A link to Daraz's page for sharing one person's freebie task (on `pages.daraz.com.bd`, with a `wh_pid` ending in `/slash/slash-share`), which asks readers to help that person, not to buy a product. A post that also has a product link or a **Page link** of an enabled merchant keeps them: its Freebie links are removed and its **Draft** waits for the operator, whatever the **Approval mode**, with a line in its **Review summary** saying so. Any other post with one is skipped whole, however it arrived: no **Draft** is made, its products are not remembered for spotting a **Duplicate**, and a message in the **Master channel** says a post was skipped and from where. A **Source edit** that adds one to a published post, or leaves only one, is not applied, with a note under the post in the **Master channel**. The rule is fixed, not a setting. Daraz's other pages on that host (campaign pages, the freebie chooser `slash-choose`) are not Freebie links.
_Avoid_: Referral link, slash link, share link

**Link generator**:
The tool in a merchant's affiliate dashboard that turns a product URL into an affiliate link (the merchants call it "deep link generation"). For Cartup, whose program is hosted on Affise, it is the dashboard's ShortLink button, and the affiliate link is a short link on `cartup.trk2afse.com` (ADR-0012).
_Avoid_: Deep link (also means links that open the merchant's mobile app)

**Merchant connection**:
An operator's access to one merchant's link generator, which the system uses to call it as them: for Daraz a logged-in session of the affiliate dashboard, for Cartup the operator's API key (ADR-0012). It can expire: Daraz logs the session out, or Cartup refuses the key.
_Avoid_: Session, cookies, API key, credentials (those are how it is stored, not what it is)

### Review and publishing

**Master channel**:
The operator's own private Telegram channel that the bot posts every **Draft** into before anything is published. Review happens there, and from it a draft goes to the **Destination channels**. Each operator has exactly one; it is never a **Destination channel** or a **Listened channel**, and nothing is processed further without it (see **Held draft**).
_Avoid_: Hub channel, staging channel, review channel

**Draft**:
A forwarded post after link conversion and formatting, posted in the **Master channel** and waiting there for the operator's decision or for automatic publishing. It exists only until it is published or rejected; its post stays in the Master channel with the outcome. What was published can still change afterwards if it is a **Followed post**.
_Avoid_: Post (ambiguous), pending item

**Held draft**:
A **Draft** that could not be posted because the operator has no usable **Master channel** (none set, or the bot can no longer post there). The operator is alerted once. When the Master channel works again, held drafts newer than the catch-up window are posted into it and older ones are skipped with a note.

**Hand-edited draft**:
A **Draft** whose post someone edited in the **Master channel** while it was waiting for a decision. The edited post (text, formatting, replaced media) is published exactly as written: links are not converted again and the footer is not re-applied. Its **Failed link** choices are replaced by Publish now and Reject. Edits made in the Master channel after the decision are ignored. A hand edit blocks every later **Source edit**, before and after publishing, but not a **Source deletion**.

**Clean draft**:
A **Draft** with no **Failed links**, whose text fits Telegram's length limit (shorter for a post with media), which is not a **Duplicate**, and which had no **Freebie link** removed. Only clean drafts auto-publish.

**Duplicate**:
A post picked up from a **Listened channel** that links to the same things as another post of the same operator: its set of product **Product keys** when it has a product (the pages and shops beside one do not count, see **Page link** and **Shop link**), otherwise its set of page and shop keys. The set must equal that of another post of the same operator that was decided within the **Duplicate window**: published (to all destination channels, to some, or possibly), rejected, or being published at that moment. A post that is only waiting in the **Master channel** makes nothing a Duplicate, and neither does one whose publishing failed everywhere. It is checked when the post arrives and again at the instant it would auto-publish, so of several posts of the same products one is published. It becomes a **Draft** that waits for the operator, with a note naming the decided post and what happened to it. When a post is decided, every other waiting draft with the same products gets that note and keeps its buttons. A post forwarded by hand is never a Duplicate, though it gets the note while it waits, and a later pickup can be a Duplicate of it. A post removed by a **Source deletion** is forgotten, so a corrected repost is not a Duplicate of it. See ADR-0008, ADR-0011 and ADR-0014.
_Avoid_: Repeat, repost (a **Re-forward** is the deliberate one)

**Duplicate window**:
How long after a post is published or rejected another post of the same products is a **Duplicate**: 24 hours by default, set in **Publishing settings**, or off. It runs from the decision, not from the post's arrival, and such a post that is itself published or rejected starts it again.

**Approval mode**:
How a **Draft** leaves the **Master channel** for the **Destination channels**: *Manual* (the operator presses Publish now or Reject) or *Auto-publish when clean* (a **Clean draft** publishes without waiting; anything else falls back to Manual). Set on each **Listened channel**, and once in **Publishing settings** for posts the operator forwards by hand.
_Avoid_: Approval rule, automation

**Auto-publish limit**:
The operator's cap on drafts auto-published per rolling hour (default 200). Over it, drafts fall back to Manual with a note.
_Avoid_: Quota, rate limit (that is Telegram's)

**Review summary**:
The bot's message under a draft's post in the **Master channel**. It carries the review buttons (Publish now, Reject), which work for anyone who can see them (ADR-0010), and is edited to show progress and then the result for each destination channel.
_Avoid_: Status message, control message

**Result line**:
The message under an auto-published draft's post in the **Master channel**, in place of a **Review summary** with buttons: what went out, from which **Listened channel**, to how many destination channels.

**Destination channel**:
A Telegram channel the operator owns, where the bot publishes for readers. Never the **Master channel**.
_Avoid_: Target, output channel

**Delivery**:
One attempt to publish one draft to one destination channel. A draft is never delivered twice to the same destination channel.

**Publishing settings**:
The single set of defaults that every draft starts from: destination channels, enabled merchants, link policies, text to strip, footer, the **Approval mode** for posts forwarded by hand, the catch-up window, the **Auto-publish limit**, and the **Duplicate window**. Its **Approval mode** covers only posts forwarded by hand: a draft from a **Listened channel** takes that channel's own mode, and a newly listed channel starts at *Manual*, whatever this one is.
_Avoid_: Rule, automation rule, preset

**Re-forward**:
The operator forwarding by hand a post that was already published. It is a deliberate repost and becomes a new draft; being forwarded by hand, it is never a **Duplicate**.

### Following the source

**Followed post**:
A post picked up from a **Listened channel** whose *Follow edits and deletions* switch is on, for the length of the **Follow window**. While it is followed, a **Source edit** or **Source deletion** carries through to its post in the **Master channel** and in every **Destination channel** it was published to. It is followed from the moment the bot records it as a **Draft**: a pickup that never reaches the bot is never followed, and neither is a post forwarded by hand. See ADR-0009.
_Avoid_: Tracked post, synced post, linked post

**Follow window**:
How long a post is a **Followed post**: 48 hours from pickup. It is fixed, not a setting.

**Source edit**:
A change the owner of a **Source channel** makes to a **Followed post**: its text, its media, or one item of an **Album**. The edited post is converted again. If the result has no **Failed links** and fits the length limit, it replaces the post everywhere without the operator's press, in both **Approval modes**; if not, nothing published changes and a note appears under the post in the Master channel. For a **Draft** still waiting, it replaces the draft's content and the draft keeps waiting. It is never applied to a **Hand-edited draft** or to what was published from one.
_Avoid_: Hand edit (that is the operator's, in the Master channel), update

**Source deletion**:
The owner of a **Source channel** deleting a **Followed post**. The post is deleted from every **Destination channel** and from the **Master channel**, hand-edited or not, and a **Draft** still waiting is dropped. Deleting every item of an **Album** is a Source deletion; deleting one item removes only that item.
_Avoid_: Reject (the operator's decision), unpublish

**Deletion record**:
What the **Review summary** or **Result line** becomes after a **Source deletion**: one line saying the source deleted the post and how many destination channels it was removed from, naming any where the deletion failed.
