# Sequence: review and publish

The primary flow, second half: someone presses a review button under the draft in the master channel, and the publisher sends the draft to each destination channel at most once, reports the result and deletes the draft. The first half is in [sequence-forward-to-review.md](sequence-forward-to-review.md).

## Button press

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator, or anyone in the master channel
    participant TG as Telegram Bot API
    participant API as Backend webhook
    participant DB as PostgreSQL
    participant Jobs as Job queue

    Op->>TG: Press a review button
    TG->>API: POST /telegram/webhook (callback_query, data "action:draft_id")
    Note over API: Who pressed is not checked (ADR-0010)
    API->>DB: SELECT draft FOR UPDATE
    alt Draft gone, still converting, or already publishing
        Note over API: Nothing changes. The notice says which.
    else Publish now, or Publish anyway
        API->>DB: SELECT channels of the draft's operator
        alt No destination channels
            Note over API: Notice: Register a destination channel in the portal first
        else Has channels
            API->>DB: INSERT deliveries (one per channel, queued), UPDATE drafts SET status publishing
            API->>DB: UPDATE remembered_posts SET outcome publishing, decided_at (the deal is taken)
            API->>Jobs: defer publish (announce)
            opt Other drafts with the same products are waiting
                API->>Jobs: defer renote_duplicates
            end
        end
    else Retry
        alt Hand-edited, or no failed link
            Note over API: Notice: Nothing to retry
        else Has failed links
            API->>DB: UPDATE link_results SET status pending WHERE failed
            API->>DB: UPDATE drafts SET status converting
            API->>Jobs: defer send_preview
        end
    else Reject
        API->>DB: UPDATE remembered_posts SET outcome rejected, decided_at
        API->>DB: DELETE drafts (link results cascade)
        API->>Jobs: defer edit_message (summary becomes "Rejected. The draft was deleted.")
        opt Other drafts with the same products are waiting
            API->>Jobs: defer renote_duplicates
        end
    end
    API->>Jobs: defer answer_button (the short notice for the presser)
    API-->>TG: 200 ok
```

## Publish job

`publish` runs on the `publishing` queue.

```mermaid
sequenceDiagram
    autonumber
    participant Jobs as Job worker (publish)
    participant DB as PostgreSQL
    participant TG as Telegram Bot API
    participant Ch as Destination channels
    actor Op as Operator

    opt First attempt after a button press
        Jobs->>TG: editMessageText summary to "Publishing to N channels…"
    end
    opt Auto-published draft, not yet shown
        Note over Jobs,TG: Posted in the master channel with "Publishing…" under it. See sequence-listening.md.
    end
    Jobs->>DB: UPDATE deliveries SET status unknown WHERE sending for longer than the send timeout

    loop Until no delivery is queued
        Jobs->>DB: SELECT queued deliveries FOR UPDATE SKIP LOCKED
        alt Every queued delivery must wait for the rate limit
            Note over Jobs: A short wait is slept out. A longer one re-queues the job and frees the worker.
        else One may go now
            Jobs->>DB: UPDATE deliveries SET status sending, claimed_at, attempts + 1
            Note over Jobs,DB: Committed before anything is sent
            alt Channel was removed
                Jobs->>DB: UPDATE deliveries SET status failed (channel removed)
            else Channel exists
                opt The bot's rights were not found fine a moment ago
                    Jobs->>TG: getChatMember (can the bot still post?)
                    Jobs->>DB: UPDATE channels SET status, last_checked_at
                end
                alt Bot is not an admin, or the channel is unreachable
                    Jobs->>DB: UPDATE deliveries SET status failed
                else Bot can post
                    Jobs->>TG: sendMessage, a media send or sendMediaGroup
                    alt Sent
                        TG-->>Ch: Post appears
                        Jobs->>DB: UPDATE deliveries SET status sent, message_ids
                    else Unclear whether it went out
                        Jobs->>DB: UPDATE deliveries SET status unknown
                    else Refused before sending, transient
                        Jobs->>DB: UPDATE deliveries SET status queued
                        Note over Jobs: The error is re-raised and the job retries later
                    else Refused for good
                        Jobs->>DB: UPDATE deliveries SET status failed (and the channel's status if it is the cause)
                    end
                end
            end
        end
    end

    Jobs->>DB: SELECT draft FOR UPDATE, SELECT deliveries
    alt A delivery is still sending (another process)
        Jobs->>Jobs: defer publish again after the send timeout
    else All finished
        alt Reviewed draft
            Jobs->>Jobs: defer edit_message (result per channel)
        else Auto-published draft
            Jobs->>Jobs: defer edit_message, or auto_result when nothing of it is shown yet
        end
        Jobs->>DB: UPDATE remembered_posts SET outcome (published, partially_published, failed or unconfirmed)
        Jobs->>DB: DELETE drafts (deliveries and link results cascade)
        opt Other drafts with the same products are waiting
            Jobs->>Jobs: defer renote_duplicates
        end
        Jobs->>TG: editMessageText or sendMessage with the result
        TG-->>Op: "Published to N channels ✓", or a line per channel, under the post in the master channel
    end
```

## A decision reaches the other drafts of the same deal

`renote_duplicates` runs when a post is decided, or its publishing ends, while other drafts with the same products still wait.

```mermaid
sequenceDiagram
    autonumber
    participant Jobs as Job worker (renote_duplicates)
    participant DB as PostgreSQL
    participant TG as Telegram Bot API

    Jobs->>DB: SELECT remembered_posts: same operator and fingerprint, outcome waiting, draft still there
    loop Each such draft, one at a time
        Jobs->>DB: SELECT draft FOR UPDATE (converting, held or ready)
        Jobs->>DB: SELECT the most recent decided post with this fingerprint, within the duplicate window
        alt One was decided, or is being published
            Jobs->>DB: UPDATE drafts SET review_note "Same products as …", duplicate (listened drafts only)
        else None (the publishing failed everywhere)
            Jobs->>DB: UPDATE drafts SET review_note without the line, duplicate false
        end
        opt The note changed and a summary is already shown
            Jobs->>Jobs: defer redraw_summary
            Jobs->>TG: editMessageText (summary with the note as it is now, buttons unchanged)
        end
    end
```

## Notes

- Source: `backend/app/review.py`, `backend/app/publishing.py`, `backend/app/duplicates.py`, `backend/app/telegram/rate_limit.py`, `backend/app/jobs.py`.
- Anyone who can see the draft where it is reviewed can decide it, for its operator (ADR-0010). The draft's row lock orders two presses, so a double tap is decided once.
- At most once: a delivery is committed as `sending` before its post is sent, and is sent again only when the send certainly did not happen. When that is unclear it is reported as `unknown` ("may have been posted; check the channel") instead of risking a second post.
- Never stuck: the publish job retries every error, and if it still gives up, startup and `/tick` queue it again for any draft left in `publishing`. See [sequence-background-jobs.md](sequence-background-jobs.md).
- The draft's final status (`published`, `partially_published`, `failed`, `unconfirmed`, `rejected`) is logged as the row is deleted and never stored on the draft. Its remembered post keeps it as the outcome, which is what makes a later listened post with the same products a Duplicate (ADR-0011).
- Taking the deal and the check before an auto-publish both lock the operator's `users` row, so of several drafts with the same products exactly one publishes without review.
- Simplified: the last-attempt handling of the retry policy and the per-channel and whole-bot rate-limit arithmetic are reduced to one branch each. A 429 from Telegram re-queues the job after `retry_after` without using up a retry.
