# 07 — "Follow edits and deletions" switch on each listened channel

**What to build:** Each listened channel has a switch, on by default, shown in the portal with its approval mode. Off → that channel's edits and deletions are ignored from that moment.

**Blocked by:** 02.

**Status:** ready-for-agent

- [ ] Schema, on the `migration` branch (additive): a boolean on `listened_channels`, default true, so existing channels follow.
- [ ] Portal API (`PUT /api/listener/channels/{chat_id}`, `portal/listener.py`) and page (`portal/src/ListenedChannels.tsx`): the switch with the approval mode and *Copy protected posts*, with one line of explanation.
- [ ] Off: changes in that channel are ignored, including for posts picked up while it was on, and edits of its posts waiting in the line are dropped. What is published stays. On again: posts still inside the follow window are followed again, and the next re-check (06) applies what was missed.
- [ ] Switching listening off for a channel does the same as switching following off: its posts are no longer heard.
- [ ] Tests: off → a deletion and an edit do nothing; default is on for a newly listed and for an existing channel; another operator can't change it; off with an edit in the line → not sent.

## Comments

**2026-12-22 — Checked against the code.** The portal's channel row now also carries *Copy protected posts* (2026-12-20); the switch sits with it. Added what happens to an edit already in the line, and to a channel no longer listened to.
