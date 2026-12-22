# Sequence: channel registration

The operator registers the Telegram channels the bot posts to: the destination channels it publishes to, and the one private master channel where drafts are reviewed (ADR-0006). For both, the bot and the operator must be admins who can post there, so nobody can use a channel that is not theirs. Requests carry the session cookie and CSRF token described in [sequence-auth.md](sequence-auth.md).

## Destination channel

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator
    participant Portal as Portal (React)
    participant API as Backend (FastAPI)
    participant DB as PostgreSQL
    participant TG as Telegram Bot API

    Op->>Portal: Enter the channel's @username or chat ID
    Portal->>API: POST /api/channels (channel)
    API->>DB: SELECT login_identities (the operator's Telegram user ID)
    alt Not an @username or a chat ID
        API-->>Portal: 422 Enter the channel's @username or chat ID
    else Reference parsed
        API->>TG: getChat
        alt Telegram refuses, or the chat is not a channel
            API-->>Portal: 422 (unreachable, or not a channel)
        else It is a channel
            API->>TG: getChatMember (the bot)
            alt Bot is not an admin with Post messages
                API-->>Portal: 422 The bot isn't an admin of this channel
            else Bot can post
                API->>TG: getChatMember (the operator)
                alt Operator is not an admin with Post messages
                    API-->>Portal: 422 You aren't an admin of this channel
                else Operator can post
                    API->>DB: SELECT master_channels (is this the operator's master channel?)
                    alt It is their master channel
                        API-->>Portal: 422 (a master channel is never a destination)
                    else It is not
                        API->>DB: INSERT channels (status ok) ON CONFLICT DO NOTHING
                        API->>DB: UPDATE listened_channels SET listening false for this chat
                        alt Already registered
                            API-->>Portal: 409 This channel is already registered
                        else New
                            API-->>Portal: 201 the channel
                        end
                    end
                end
            end
        end
    end
```

## Master channel

Setting a master channel replaces any the operator had. The three Telegram checks are the same as above (`administered_channel`) and are drawn as one step.

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator
    participant Portal as Portal (React)
    participant API as Backend (FastAPI)
    participant TG as Telegram Bot API
    participant DB as PostgreSQL
    participant Jobs as Job queue

    Op->>Portal: Enter the channel's @username or chat ID
    Portal->>API: PUT /api/master-channel (channel)
    API->>TG: getChat, getChatMember (the bot), getChatMember (the operator)
    alt Not a channel, or the bot or the operator can't post there
        API-->>Portal: 422 with the reason
    else Both can post
        API->>DB: SELECT channels, listened_channels for this chat
        alt One of the operator's destination channels, a channel they listen to, or a public channel
            API-->>Portal: 422 with the reason
        else A separate, private channel
            API->>DB: UPSERT master_channels (one per operator, status ok)
            API->>DB: Release the held drafts (see sequence-forward-to-review.md)
            API->>Jobs: defer send_preview for each released draft
            API-->>Portal: 200 the master channel, held_drafts
        end
    end
```

## Notes

- Source: `backend/app/portal/channels.py`, `backend/app/channels.py`, `backend/app/portal/master_channel.py`, `backend/app/master_channel.py`.
- The master channel has to be private: readers must not see drafts. A public one is refused, and one made public later gets the status `public` when a re-verify finds out, and stops being used.
- While an operator has no usable master channel, their drafts are held and they are alerted once in the operator chat.
- A destination channel is never listened to: the listener would pick up the bot's own posts and publish them again, so registering one switches its listening off.
- When Telegram does not answer at all (network error, rate limit, server error), any of the three calls ends in 502 "Telegram didn't answer. Please try again."
- Not drawn: `POST /api/channels/{id}/verify` repeats `getChat` and the bot's `getChatMember` and records the status, and `DELETE /api/channels/{id}` removes the channel. `GET /api/master-channel`, `POST /api/master-channel/verify` and `DELETE /api/master-channel` do the same for the master channel; a re-verify that finds it usable also releases the held drafts. The publisher re-checks the bot's rights before a send unless they were found fine a moment ago.
