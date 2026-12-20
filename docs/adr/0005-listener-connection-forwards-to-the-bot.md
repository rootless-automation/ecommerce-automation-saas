---
Status: accepted (2026-12-03). Superseded in part by ADR-0013 (2026-12-20): a channel with "Restrict saving content" can now be listened to, by sending the bot a copy of its posts when the operator agrees for that channel. Supersedes the "no listening" part of ADR-0001; forwarding to the bot stays the only way content enters. Terminology: "master channel" here means what ADR-0006 renamed **Source channel**.
---

# Listening to master channels through the operator's own Telegram account, which forwards to the bot

Phase 2 wants deal posts picked up automatically instead of forwarded by hand, which ADR-0001 ruled out. A bot cannot read channels where it is not an admin, and master channels belong to other people, so listening needs a Telegram *user* account (MTProto, Telethon). Each operator connects their own account in the portal (phone, login code, 2FA password) as a **listener connection**, stored per `user_id` with the session string encrypted by the credential vault (ADR-0003). The listener does not write drafts itself: it **forwards each matching post from that account into its private chat with the bot**, and the existing webhook pipeline takes over. A forward reaches the bot with full text, entities, URL buttons and Bot API `file_id`s, so the bot still republishes media by `file_id` and nothing is stored (ADR-0001, ADR-0002). Media seen through MTProto has no `file_id` the Bot API can use, so writing drafts directly would mean downloading and re-uploading every photo and video.

## Considered Options

- **A dedicated account owned by the system**: rejected. In a SaaS each operator watches their own master channels, and a ban would hit every operator at once.
- **The listener writes drafts directly**: rejected because of media (above). Its one advantage, reading channels with "Restrict saving content", copies content the channel's owner chose to protect.
- **A separate Render background worker for the listener**: deferred. For now the listener runs as a supervised task inside the always-on web service, behind its own module boundary, so that moving it out is a deploy change.

## Consequences

- The web service must never sleep: it moves to a paid Render plan (see the note in ADR-0002). A redeploy restarts the listener, which then catches up on posts from the last 30 minutes per listened channel and skips older ones, with a count sent to the operator chat.
- One system-wide Telegram application ID and hash (from my.telegram.org) are server configuration, like the bot token.
- If the operator connects their personal account, the listener's forwards come from the same Telegram user as their manual forwards. The listener records each `(master chat ID, message ID)` before forwarding, with the origin Telegram will show on the forward (the channel a repost came from, or only a date for a group's post), so that the webhook can tell the two apart and route a forward from any listener account to its operator. It deletes its forward from the chat once the webhook has stored it, so the operator chat is not filled with them.
- The listener never listens to the operator's own destination channels and ignores the bot's own posts, so that auto-publish cannot loop.
- A session the listener depends on can expire or be banned. It is handled like a merchant connection: one alert, and "Reconnect" in the portal. Connecting a personal account carries the ban risk, so the portal recommends a spare account.
- Channels with "Restrict saving content" still cannot be listened to, because they cannot be forwarded.
