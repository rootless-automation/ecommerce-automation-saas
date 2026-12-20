---
Status: accepted (2026-12-20). To build: `.scratch/protected-channels/`. Supersedes ADR-0005's last consequence ("Channels with 'Restrict saving content' still cannot be listened to") and its reason for rejecting the read of such channels. Two points under "To verify" are assumed, not tested.
---

# A protected channel is listened to by copying its posts, when the operator agrees for that channel

A **Source channel** whose owner has switched on Telegram's "Restrict saving content" (a **Protected channel**) cannot be forwarded from, by anyone. Until now the listener's forward of such a post was refused (`CHAT_FORWARDS_RESTRICTED`) and the post was dropped with a line in the log, while the portal let listening be switched on and showed nothing. The operator asked that such channels be listened to all the same. From now on the **Listener connection** sends the bot a **Copy** of a protected channel's post in place of a forward: the same text, media and URL buttons, sent as a new message. It does so only for a channel whose *Copy protected posts* switch the operator has turned on.

This does what the channel owner's setting exists to prevent, and ADR-0005 turned it down for that reason. The operator decided otherwise on 2026-12-20, knowing the cost: it is the one thing the system does that Telegram's own rules are set against, it raises the risk to the listener account, and with the system's single Telegram application (ADR-0005) one operator's use puts every operator's listening at risk. The per-channel consent, the server setting and the rule that a channel that becomes protected is not copied until the operator says so are there because of it.

## Decisions

- **Consent is per channel and never assumed.** A Protected channel shows a *Protected* mark in the portal and a second switch, *Copy protected posts*, off by default. The switch says that the channel's owner has restricted copying and repeats the advice to use a spare account.
- **A Listened channel that becomes protected stops being picked up**, the operator gets one alert in the operator chat, and the portal shows the mark with the switch off. A channel that stops being protected is forwarded from again without anyone's press; its switch is remembered in case protection returns.
- **The listener forwards whenever the channel allows it and copies only when it doesn't.** An unprotected channel is unchanged and never pays for a download.
- **The listener sends the Copy to the bot, in its chat with the bot.** The webhook stays the only way content enters, and everything after it is unchanged. The bot gets `file_id`s of its own for the media, so nothing is stored (ADR-0001, ADR-0002).
- **The Copy replies to a marker message.** The listener first sends a short message holding a token and the post's URL buttons, then sends the Copy as a reply to it. The webhook reads the token from the replied-to message to find the pickup, and restores the buttons on the draft (a user account can't attach buttons). A message that is not a forward and carries no valid token is ignored, as before. The draft's **Source channel** comes from the pickup, since a Copy has no forward origin.
- **Media goes through a temporary file**, deleted once the Copy is sent, never held in memory. **A file over 50 MB is not copied**: the post is skipped. The cap is fixed, not a setting.
- **A protected post arrives whole or is skipped with a reason.** A post that can't be sent (a file over the cap, text longer than the listener account may send, or still failing after three attempts) is skipped, with a note in the **Master channel** naming the channel and the reason. Custom emoji, which only Premium accounts can send, arrive as the standard emoji they stand for, with no note.
- **Copies wait in the account's one line of forwards**, oldest first. The account does one thing at a time.
- **Copied posts are Followed posts by the same rules** (ADR-0009). This work builds one seam, "send this post to the bot", which forwards or copies. Follow-the-source sends an edited post through it; an edit that changes only the text of a copied post sends the text alone.
- **Protected channels are reached only by listening.** The operator can't send one of their posts by hand.
- **One server setting, `LISTENER_COPY_PROTECTED`, on by default, lets the system owner stop all copying.** Off, the switch is not offered and nothing is copied; each channel's choice is kept.

## Considered Options

- **Every protected Listened channel is copied, with no extra step**: rejected. Copying would stop being a deliberate act, and a channel that turned protection on would be copied from without the operator ever deciding.
- **Only channels the listener account created**: rejected. Nobody's choice is overridden there, but those are not the channels the operator needs.
- **Consent once for the account**: rejected, for the same reason as the first.
- **The listener writes the draft itself**, uploading through the Bot API: rejected. A second way in beside the webhook, and the Bot API's 50 MB upload limit.
- **Store the media and send it from a URL**: rejected. It brings in the storage ADR-0002 avoided.
- **A token in the text or caption**: kept as the fallback (see "To verify"). It changes the content in transit, and a caption near the limit would no longer fit.
- **Take the next message that isn't a forward as the oldest waiting Copy**: rejected. It breaks when the listener is the operator's own account and they type to the bot, and when updates arrive out of order.
- **No size limit**, or **the post without its media over the limit**: rejected. A large video holds up every post behind it, and a deal post without its picture is not the post its source made.
- **Skip a post that loses its custom emoji**: rejected. Deal channels use them often, and they carry nothing the pipeline uses.
- **Cut a caption that is too long**: rejected. It can cut a link in half or drop the price.
- **Forwards go ahead of Copies, or a second line for Copies**: deferred. The first is a small change to the line if campaigns show protected channels holding the others up; the second has the account doing two things at once.
- **A post link sent to the bot fetches one protected post by hand**: rejected for now. It is a second way in with its own failures, and one pasted link would copy from a channel the operator never agreed to.
- **Copying allowed operator by operator**: deferred until there are operators enough to need it.
- **Test Telegram's behaviour with a script before building**: not done; the operator chose to build on the assumptions below.

## Consequences

- Three additions to the schema, on the `migration` branch: whether a listened channel is protected, its *Copy protected posts* choice, and the token of a pickup sent as a Copy.
- The listener account downloads and uploads files. One copy takes seconds, a 50 MB video up to a minute or so, and the posts behind it in the account's line wait for it. In a campaign a protected channel slows the pickups of the others.
- The Copy and its marker are deleted from the listener's chat with the bot once the webhook has stored the post, as forwards are.
- A post that is itself a repost of another channel names the protected channel as its **Source channel**, not the channel it first came from: the Copy carries no origin.
- A single protected message in an unprotected channel (a bot's post sent with protection) is not told apart from the channel being protected: its refused forward marks the channel protected until a later post shows it is not. At worst the operator gets an alert they don't need.
- The user manual's three statements that a protected channel can't be listened to are replaced.
- If Telegram objects, `LISTENER_COPY_PROTECTED=false` and a restart stop copying, with no release.

## To verify

- **That every item of an album sent as a reply carries the replied-to message in the bot's update.** If not, the token goes in the caption of every album item and the webhook strips it.
- **That a protected post's media can't be sent again by reference**, without downloading it. If it can, the cap and the temporary files are mostly unnecessary.
