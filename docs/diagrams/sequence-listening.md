# Sequence: listening and auto-publish

The listener runs inside the web process as the operator's own Telegram account. When a listened channel posts something with a merchant link, the listener records a pickup, which puts the post in the account's line of forwards, and sends it to the bot: forwarded, or as a copy when the channel is protected. The webhook recognises it as a pickup, and the draft then follows the normal pipeline. A clean draft in auto mode publishes without review.

## Listened post to pickup

```mermaid
sequenceDiagram
    autonumber
    participant Src as Listened channel
    participant MT as Telegram (MTProto)
    participant L as Listener runtime
    participant DB as PostgreSQL
    participant Jobs as Job queue

    Src->>MT: New post
    MT->>L: on_post (ChannelPost)
    alt Chat is not in the operator's in-memory listened set
        Note over L: Ignored
    else Listened chat
        L->>DB: SELECT listened_channels (listening), UPDATE listener_connections SET last_post_at
        opt Telegram says the channel's protection changed
            L->>DB: UPDATE listened_channels SET protected
            opt It became protected, and its posts are not copied
                L->>Jobs: defer protected_channel_alert
            end
        end
        alt Protected, and not copied
            Note over L: Skipped, no pickup
        else A destination or master channel, no merchant link, the bot's own post, or the operator is off the allowlist
            Note over L: Skipped, no pickup
        else Worth sending
            L->>DB: INSERT listener_pickups ON CONFLICT DO NOTHING (origin chat, message IDs, date)
            alt Already picked up and sent (heard twice)
                Note over L: Skipped
            else Every merchant in the post has an expired connection
                L->>DB: UPDATE merchant_connections SET skipped_while_expired + 1
                L->>DB: UPDATE listener_pickups SET matched = all (counted once, never sent)
            else In line
                Note over L: The account's line of forwards is worked (next diagram)
            end
        end
        L->>DB: UPDATE listened_channels SET last_seen_message_id (never backwards)
    end
```

## The line of forwards

Each listener account sends its pickups to the bot one at a time, oldest first, with a gap between them (`LISTENER_FORWARD_GAP_SECONDS`). The line is the operator's pickups not yet sent, so it survives a restart; it is worked by whoever puts a post in it, after catch-up, and by the listener's regular check.

```mermaid
sequenceDiagram
    autonumber
    participant L as Listener (ForwardLine)
    participant DB as PostgreSQL
    participant MT as Telegram (MTProto)
    participant Bot as The bot's chat
    participant Jobs as Job queue

    loop Until the line is empty, or Telegram asks for a long wait
        L->>DB: SELECT the oldest waiting listener_pickups, SELECT publishing_settings.catch_up_minutes
        alt It waited longer than the catch-up window
            L->>DB: UPDATE listener_pickups SET matched = all (given up)
        else Still fresh
            Note over L: Waits out the gap since the account's last send
            L->>DB: SELECT listened_channels, UPDATE listener_pickups SET attempted_at (and copy_token for a copy)
            alt The channel is not protected
                L->>MT: forward(post) to the bot
                MT-->>Bot: The forwarded post
            else Protected, and copied (ADR-0013)
                L->>MT: copy: send a marker message (token, the post's URL buttons)
                L->>MT: Download the post's files, send text and media again as replies to the marker
                MT-->>Bot: Marker, then the copy
            else Protected, and not copied
                L->>DB: DELETE listener_pickups
            end
            alt Sent
                MT-->>L: IDs of the messages in the chat with the bot
                L->>DB: UPDATE listener_pickups SET forwarded_message_ids RETURNING matched
                opt The bot has received it already
                    L->>Jobs: defer delete_listener_forward
                end
            else FloodWait, short
                Note over L: Slept out, then tried again, at most 3 times
            else FloodWait, long
                Note over L: The whole line pauses. The post stays in it.
            else The forward is refused because the channel is protected
                L->>DB: UPDATE listened_channels SET protected
                Note over L: Sent as a copy if its posts are copied. Otherwise the pickup is deleted and the operator alerted.
            else A copy can't be made (file over 50 MB, text too long, no answer 3 times, refused)
                L->>DB: UPDATE listener_pickups SET matched = all
                L->>Jobs: defer copy_skipped_note (a note in the master channel)
            else A forward is refused for another reason, or nothing came of it
                L->>DB: DELETE listener_pickups
            else The session ended, or Telegram can't be reached
                Note over L: The post stays in line for the next connection
            end
        end
    end
    opt Some posts were given up
        L->>Jobs: defer forwards_given_up_note (operator chat)
    end
```

## The bot receives it

```mermaid
sequenceDiagram
    autonumber
    participant TG as Telegram Bot API
    participant API as Backend webhook
    participant DB as PostgreSQL
    participant Jobs as Job queue
    participant L as Listener runtime
    participant MT as Telegram (MTProto)

    TG->>API: POST /telegram/webhook (message from the listener account)
    API->>DB: resolve_operator, else listener_owner: whose active listener is the sender?
    alt A forward
        API->>DB: match_forward: SELECT listener_pickups FOR UPDATE by origin, matched + 1
    else Not a forward
        API->>DB: match_copy: SELECT listener_pickups FOR UPDATE by the replied-to marker's copy_token, matched + 1
        Note over API: The copy's buttons come from the marker, its source channel from the pickup
    end
    alt No pickup matches
        Note over API: A forward is taken as made by hand. Anything else, the marker included, is ignored.
    else Matched
        API->>DB: approval_mode_for: the listened channel's approval_mode
        API->>DB: INSERT drafts (listened_channel_id, approval_mode, operator_chat_id = the operator's own chat)
        API->>Jobs: defer send_preview
        opt First message matched, and the listener has recorded the IDs
            API->>Jobs: defer delete_listener_forward
        end
    end
    API-->>TG: 200 ok
    Jobs->>L: delete_forward
    L->>MT: delete_own (the forward, or the marker and copy, in the listener's chat with the bot)
```

## Auto-publish when clean

This replaces the review branch at the end of `send_preview`, after the links are converted (see [sequence-forward-to-review.md](sequence-forward-to-review.md)).

```mermaid
sequenceDiagram
    autonumber
    participant Jobs as Job worker
    participant DB as PostgreSQL
    participant TG as Telegram Bot API
    actor Op as Operator

    Jobs->>DB: SELECT draft FOR UPDATE, SELECT link_results
    alt Manual mode, a failed link, a Freebie link taken out, a Duplicate, text over Telegram's limit, or already shown
        Note over Jobs: Shown for review as usual
    else Auto mode and clean
        Jobs->>DB: SELECT channels (any destination?)
        alt No destination channels
            Note over Jobs: Shown for review
        else Has destinations
            Jobs->>DB: SELECT users FOR NO KEY UPDATE (the operator's lock)
            Jobs->>DB: SELECT remembered_posts: the same products decided, or being published, meanwhile?
            alt Yes (listened drafts only)
                Jobs->>DB: UPDATE drafts SET duplicate, review_note "Same products as …"
                Note over Jobs: Shown for review with the note
            else No
                Jobs->>DB: COUNT auto_publish_events in the window
                alt Limit reached
                    Jobs->>DB: UPDATE drafts SET approval_mode manual, review_note "Auto-publish limit reached"
                    Note over Jobs: Shown for review with the note
                else Under the limit
                    Jobs->>DB: INSERT auto_publish_events
                    Jobs->>DB: INSERT deliveries, UPDATE drafts SET status publishing, auto_published_from
                    Jobs->>DB: UPDATE remembered_posts SET outcome publishing (the deal is taken)
                    Jobs->>TG: deleteMessage (the "Converting…" acknowledgement, if any)
                    Jobs->>Jobs: defer publish
                end
            end
        end
    end

    Note over Jobs,TG: publish job runs as in sequence-review-and-publish.md
    Note over Jobs,TG: Before its first delivery it posts the draft in the master channel with "Publishing…" under it, if the channel has a turn free
    alt Delivered to every channel
        Jobs->>TG: editMessageText "✅ Auto-published … from the channel → N/N channels"
    else Anything else
        Jobs->>TG: editMessageText with the per-channel result
    end
    TG-->>Op: Result under the post in the master channel
```

## Catch-up after downtime

```mermaid
sequenceDiagram
    autonumber
    participant L as Listener runtime
    participant DB as PostgreSQL
    participant MT as Telegram (MTProto)
    participant Jobs as Job queue
    participant TG as Telegram Bot API
    actor Op as Operator

    Note over L: On every connect and reconnect
    L->>DB: SELECT listener_connections with the sealed session, open it with the vault
    L->>MT: connect(session), listen
    MT-->>L: on_ready
    L->>DB: SELECT publishing_settings.catch_up_minutes
    L->>DB: SELECT listened_channels (listening, last_seen_message_id set)
    loop Each listened channel
        L->>MT: history(chat, after last_seen_message_id)
        MT-->>L: Missed posts, oldest first
        loop Each missed post
            alt Older than the catch-up window
                L->>DB: UPDATE listened_channels SET last_seen_message_id
                Note over L: Counted as skipped if it would have been sent
            else Within the window
                Note over L: Handled as if heard live (first diagram)
            end
        end
    end
    Note over L: The line of forwards is worked, for posts an earlier connection left in it
    opt Some posts were skipped
        L->>Jobs: defer catch_up_note
        Jobs->>TG: sendMessage "Listener was offline about … skipped N posts older than M min."
        TG-->>Op: Note in the operator chat
    end

    alt Telegram ended the session (at any point)
        L->>DB: UPDATE listener_connections SET status expired, expired_at, last_error
        L->>Jobs: defer listener_expiry_alert
        Note over L: This operator's listener stops until they log in again
    else Connection dropped, or Telegram stops answering the regular check
        Note over L: Reconnects with exponential backoff, up to 300 s
    end
```

## Notes

- Source: `backend/app/listener/runtime.py`, `backend/app/listener/pickups.py`, `backend/app/listener/protected.py`, `backend/app/listener/marker.py`, `backend/app/listener/telethon_mtproto.py`, `backend/app/listener/catch_up.py`, `backend/app/telegram/webhook.py`, `backend/app/review.py`, `backend/app/duplicates.py`, `backend/app/publishing.py`, `backend/app/publishing_settings.py`.
- The pickup is how the webhook tells the listener's forward from one the operator made by hand, even when the listener is the operator's own account. Each pickup message is matched once.
- A channel origin is matched by chat and message ID; a group's post, or a repost of a person, carries only a date and is matched by that. A copy has no origin at all and is matched by the token in the marker it replies to.
- A protected channel's posts are copied only while the operator has switched "Copy protected posts" on for that channel and the system owner allows copying (`LISTENER_COPY_PROTECTED`). A post is put in line only then, and a post that can't be copied is skipped with a note, never held.
- The send and the webhook race: whichever finishes second queues the deletion of the listener's own messages. The pickup's row lock orders them.
- Drafts, results and skip notes go to the operator's master channel (ADR-0006); alerts and the other notes go to the operator's own chat with the bot, not the listener account's.
- Simplified: album parts from a listened channel go through the album path, and each part matches the same pickup. An auto-published draft that the master channel had no turn for, or that was recorded without a master channel, gets its post and result from the `auto_result` job instead of an edit.
