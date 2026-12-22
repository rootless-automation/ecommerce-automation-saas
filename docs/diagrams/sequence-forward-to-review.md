# Sequence: forward to review

The primary flow, first half (ADR-0001, ADR-0006): the operator forwards a post to the bot, the webhook records it as a draft and acknowledges at once, and a job processes and converts the links and posts the draft in the operator's master channel with review buttons, or holds it when they have no usable master channel. What happens after a button is pressed is in [sequence-review-and-publish.md](sequence-review-and-publish.md).

## Webhook: record the forward

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator
    participant TG as Telegram Bot API
    participant API as Backend webhook
    participant DB as PostgreSQL
    participant Jobs as Job queue

    Op->>TG: Forward a post to the bot
    TG->>API: POST /telegram/webhook (update)
    alt Secret token header missing or wrong
        API-->>TG: 401 Invalid secret token
    else Secret matches
        API->>DB: resolve_operator: login_identities JOIN allowlist
        opt Sender is not an operator
            API->>DB: Is the sender an active listener account? (listener_connections)
        end
        alt Stranger
            Note over API: Logged only. No reply is sent.
            API-->>TG: 200 ok
        else Operator, or their listener account
            alt The message is a forward
                API->>DB: match_forward: a recent listener_pickups row for this origin?
            else Not a forward
                API->>DB: match_copy: does it reply to a marker with a recent pickup's token?
            end
            alt Not a forward and not a listener's copy, or an unsupported kind
                Note over API: Logged only
                API-->>TG: 200 ok
            else A post to record
                API->>DB: approval_mode_for: the listened channel's mode, or the manual-forward mode
                alt Part of an album (media_group_id)
                    API->>DB: Claim update_id in telegram_updates
                    API->>DB: INSERT collecting draft ON CONFLICT DO NOTHING, append to album_parts
                    API->>Jobs: defer flush_album in album_quiet_seconds (one per album)
                else Single post
                    API->>DB: Claim update_id in telegram_updates
                    alt Redelivery inside the dedup window
                        API->>DB: SELECT the draft already made for this update
                    else New update
                        API->>DB: INSERT drafts (status converting), link the update to it
                    end
                    API->>Jobs: defer send_preview (queueing lock per draft)
                end
                API-->>TG: 200 ok
            end
        end
    end
```

## Album assembly

```mermaid
sequenceDiagram
    autonumber
    participant Jobs as Job worker
    participant DB as PostgreSQL

    Jobs->>DB: flush_album: SELECT draft FOR UPDATE
    alt Draft gone or no longer collecting
        Note over Jobs: Nothing to do
    else A part arrived within the quiet period, and the maximum wait has not passed
        Jobs->>Jobs: defer flush_album again for when it is due
    else Parts have stopped arriving
        Jobs->>DB: UPDATE drafts: forwarded_content from the parts, album_parts emptied, status converting
        Jobs->>Jobs: defer send_preview
    end
```

## Job: process and convert the links

`send_preview` runs on the `conversion` queue. It processes the links first, because a post with nothing to publish is skipped before anything is shown.

```mermaid
sequenceDiagram
    autonumber
    participant Jobs as Job worker (send_preview)
    participant DB as PostgreSQL
    participant Web as Link targets (HTTP)
    participant TG as Telegram Bot API
    participant Merchant as Merchant (Daraz or Cartup)
    participant MC as Master channel

    Jobs->>DB: SELECT draft (must be converting, links not processed yet)
    Note over Jobs,Web: process_links: find every link, @mention and email address, and classify each
    loop Each short or unknown link, concurrently
        Jobs->>Web: Follow redirects (LinkExpander)
        Web-->>Jobs: Final URL, or an expansion error
    end
    Note over Jobs: Taken out: links and mentions of the source channel, Social links, and Freebie links beside something to convert

    alt Only a Freebie link, or nothing left once its links are taken out
        Jobs->>DB: SELECT draft FOR UPDATE, SELECT master_channels (status ok)
        opt A usable master channel
            Jobs->>TG: sendMessage "Skipped a post from …" with the reason, in the channel's turn
            TG-->>MC: Skip note
        end
        Jobs->>DB: DELETE drafts (nothing stored or remembered)
    else Something to publish
        Jobs->>DB: SELECT draft FOR UPDATE
        Jobs->>DB: UPDATE drafts SET processed_content, INSERT link_results (product, page and shop links pending)
        Note over Jobs,DB: duplicates.spot, in the same transaction
        opt The post has product keys
            opt A listened post, and the same products were decided within the duplicate window
                Jobs->>DB: UPDATE drafts SET duplicate, review_note "Same products as …"
            end
            Jobs->>DB: INSERT remembered_posts (fingerprint, draft_id, outcome waiting)
        end

        Jobs->>DB: SELECT draft FOR UPDATE, SELECT master_channels (status ok)
        opt A usable master channel with a turn free, and no burst of converting drafts
            Jobs->>TG: sendMessage "Converting…"
            TG-->>MC: Acknowledgement
            Jobs->>DB: UPDATE drafts SET review_chat_id, ack_message_id
        end

        Note over Jobs,Merchant: Converter: pending links by merchant, in reading order
        Jobs->>DB: SELECT affiliate_link_cache for all of the merchant's links (user, product_key, not expired)
        Jobs->>DB: UPDATE link_results SET status cached, affiliate_url (those found)
        loop Each link the cache did not answer
            Jobs->>DB: SELECT merchant_connections (status, digest of the secret), open the secret with the vault
            alt Not connected, known to be expired, or unreadable
                Jobs->>DB: UPDATE link_results SET status failed, error
            else Credentials opened
                Note over Jobs: MerchantPacer: one call at a time per operator and merchant, a random gap apart. The cache is asked again once the turn comes.
                Jobs->>Merchant: Link generator (clean URL, operator's cookies or API key)
                alt Affiliate link returned
                    Jobs->>DB: UPSERT affiliate_link_cache, UPDATE link_results SET status converted
                    Jobs->>DB: UPDATE merchant_connections SET last_verified_at (first success only)
                    opt Daraz set new cookies with its answer
                        Jobs->>DB: UPDATE merchant_connections SET secret (re-sealed)
                    end
                else The merchant refuses the credentials
                    Jobs->>DB: UPDATE merchant_connections SET status expired, INSERT connection_expiries
                    Jobs->>Jobs: defer expiry_alert
                    Jobs->>DB: UPDATE link_results SET status failed (connection expired)
                else The merchant refuses the link or does not answer
                    Jobs->>DB: UPDATE link_results SET status failed, error
                end
            end
        end
    end
```

## Job: show for review

The last step of `send_preview`, once the links are converted.

```mermaid
sequenceDiagram
    autonumber
    participant Jobs as Job worker (send_preview)
    participant DB as PostgreSQL
    participant TG as Telegram Bot API
    participant MC as Master channel
    actor Op as Operator

    Jobs->>DB: SELECT draft FOR UPDATE, SELECT link_results
    alt No usable master channel (none set, or its status is not ok)
        Jobs->>DB: UPDATE drafts SET status held
        Jobs->>DB: UPDATE users SET master_channel_alerted_at (only if it was null)
        opt First held draft of this outage
            Jobs->>Jobs: defer master_channel_alert
            TG-->>Op: "⚠ Drafts are waiting…" in the operator chat
        end
    else Auto mode, clean, and never shown
        Note over Jobs: Publishes without review: the publish job posts it in the master channel. See sequence-listening.md.
    else Goes to review
        Note over Jobs: The post's turn and the summary's are taken together from the master channel's rate limiter
        alt The channel's turn is far off (MustWait)
            Jobs->>Jobs: defer send_preview on the results queue, for the turn booked
        else Its turn has come
            Jobs->>TG: sendMessage, a media send or sendMediaGroup (the converted post)
            alt The bot can't post there (removed, rights lost, channel gone)
                Jobs->>DB: UPDATE master_channels SET status, UPDATE drafts SET status held
                Note over Jobs: Alerted once, as above
            else Posted
                TG-->>MC: The draft's post
                Jobs->>DB: UPDATE drafts SET preview_message_ids, publishable_content
                Jobs->>TG: sendMessage (review note, source, link summary, review buttons)
                TG-->>MC: Summary: Publish now and Reject, or Retry, Publish anyway and Reject when links failed
                Jobs->>DB: UPDATE drafts SET summary_message_id
                Jobs->>TG: deleteMessage (the acknowledgement, if one was sent)
                Jobs->>DB: UPDATE drafts SET status ready
            end
        end
    end
```

## Held drafts are released

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator
    participant API as Portal API / tick
    participant DB as PostgreSQL
    participant Jobs as Job queue
    participant TG as Telegram Bot API

    alt The operator sets a master channel, or presses Re-verify
        Op->>API: PUT /api/master-channel, or POST /api/master-channel/verify
    else The scheduled check (POST /tick)
        API->>DB: SELECT master_channels that have held drafts
    end
    API->>TG: getChat, getChatMember (may the bot post, and is the channel private?)
    API->>DB: UPDATE master_channels SET status
    opt Status ok
        API->>DB: SELECT held drafts FOR UPDATE, oldest first
        loop Each held draft
            alt Older than the operator's catch-up window
                API->>DB: UPDATE remembered_posts SET outcome skipped
                API->>DB: DELETE the draft
            else Recent
                API->>DB: UPDATE drafts SET status converting
                API->>Jobs: defer send_preview
            end
        end
        API->>DB: UPDATE users SET master_channel_alerted_at = null
        opt Some were deleted
            API->>Jobs: defer held_drafts_note
            TG-->>Op: "…skipped N drafts held longer than M min." in the operator chat
        end
    end
```

## A post edited in the master channel

```mermaid
sequenceDiagram
    autonumber
    actor Ed as Operator, or an admin who may edit
    participant TG as Telegram Bot API
    participant API as Backend webhook
    participant DB as PostgreSQL
    participant Jobs as Job queue

    Ed->>TG: Edit a draft's post in the master channel
    TG->>API: POST /telegram/webhook (edited_channel_post: the post as it is now)
    API->>DB: SELECT draft by review_chat_id and preview_message_ids FOR UPDATE
    alt No such draft, not ready, or nothing changed
        Note over API: Ignored
    else A waiting draft
        API->>DB: UPDATE drafts SET publishable_content (as edited), hand_edited
        API->>Jobs: defer redraw_summary (one waiting per draft)
        Jobs->>TG: editMessageText (summary: "Edited by hand", Publish now and Reject)
    end
    API-->>TG: 200 ok
```

## Notes

- Source: `backend/app/telegram/webhook.py`, `backend/app/drafts.py`, `backend/app/albums.py`, `backend/app/review.py`, `backend/app/master_channel.py`, `backend/app/duplicates.py`, `backend/app/links/drafts.py`, `backend/app/links/pipeline.py`, `backend/app/links/social.py`, `backend/app/links/conversion.py`, `backend/app/connections.py`, `backend/app/links/daraz.py`, `backend/app/links/cartup.py`, `backend/app/telegram/rate_limit.py`.
- The webhook does no slow work. Everything that calls Telegram or a merchant runs in a job, in a worker inside the same web process.
- Each step of `send_preview` is committed as it finishes, so a retried job does not send the post or summary twice. A draft left `converting` with nothing done to it is queued again by `/tick` ([sequence-background-jobs.md](sequence-background-jobs.md)).
- What the link pipeline makes of a link: a product, page or shop link of an enabled merchant is converted; a Freebie link is taken out, and a post with nothing else to convert is skipped whole; Social links (WhatsApp, YouTube, Facebook, Messenger, Instagram, TikTok, Telegram, @mentions, email addresses) and links back to the source channel are taken out with their lines; anything else stays as it is.
- Only a listened post can be a Duplicate, and only of a post that was decided (published, rejected, or being published), not of one still waiting (ADR-0008, ADR-0011). A post with no product is compared on its pages and shops (ADR-0014). A hand forward is remembered and may carry the note, but is never held as a Duplicate.
- The process keeps each merchant connection's sealed secret as it last read it, and asks the database for the stored secret's digest; the secret itself is read again only when it has changed.
- A draft's review chat is fixed when it is first posted. Drafts shown in the operator chat before master channels keep it and are reviewed there; no new draft is.
- Telegram does not say who edited a channel post, and does not report deletions.
- A failed link is published with its clean URL (no affiliate credit) unless it is retried.
- On the tick, a master channel whose status is already ok is not asked about again: its held drafts are released at once.
- Simplified: the album path's dedup and row locking, the "Converting…" shown in an existing summary on a retry, and the job retry policy (transient Telegram and database errors with backoff, at most 3 retries; waits for a rate limit are not counted as failures) are not drawn. The listener's side of a listened post or a copy is in [sequence-listening.md](sequence-listening.md).
