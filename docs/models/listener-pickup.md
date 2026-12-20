# ListenerPickup

**Table:** `listener_pickups`  
**Defined in:** `backend/app/models.py` (`ListenerPickup`)

## Purpose

A post the listener picked up in a listened channel and forwarded to the bot. It is how the webhook tells the listener's forwards, and their channel, from the operator's own forwards, and which messages to delete from the listener's chat with the bot afterwards.

## Fields

"null" means the column is nullable; every other column is `NOT NULL`.

| Field | Type | Constraints | Meaning |
| --- | --- | --- | --- |
| `id` | uuid | PK | |
| `user_id` | uuid | FK `users.id`, indexed, unique with `chat_id`, `message_id` | The operator |
| `listened_channel_id` | uuid | FK `listened_channels.id` | The channel it was heard in |
| `chat_id` | bigint | part of the unique key | The channel's chat ID |
| `message_id` | bigint | part of the unique key | The post's first message |
| `message_ids` | jsonb | | All of the post's messages (an album has several) |
| `origin_chat_id` | bigint | null | The origin the bot will see on the forward; null when only a date is carried |
| `origin_message_ids` | jsonb | null | The origin's message IDs, for a channel origin |
| `origin_date` | bigint | | The origin's date, in Unix seconds |
| `forwarded_message_ids` | jsonb | default `[]` | The forward's messages in the listener's chat with the bot |
| `picked_up_at` | timestamptz | default now, indexed | When it was picked up |
| `attempted_at` | timestamptz | default now | When the latest forward attempt started |
| `matched` | int | default 0 | How many of its messages the bot has received as the listener's forwards |
| `copy_token` | varchar(64) | null | Set when the post goes to the bot as a Copy (ADR-0013): the token in the marker message the copy replies to, by which the webhook finds this pickup |

## Relationships

Many-to-one to [`users`](user.md) and to [`listened_channels`](listened-channel.md), both `ON DELETE CASCADE`.

## Use cases

| Operation | Business action | Where |
| --- | --- | --- |
| Create | Record a post worth forwarding (insert, ignored if it was already picked up) | `backend/app/listener/pickups.py` `_pick_up` |
| Update | Stamp each forward attempt, so a delayed forward still matches | `backend/app/listener/pickups.py` `_forward` |
| Update | Record the forwarded copies' message IDs | `backend/app/listener/pickups.py` `_forward_picked_up` |
| Delete | The forward failed, so the post may be picked up again | `backend/app/listener/pickups.py` `_drop` |
| Read (row lock), Update | The webhook matches an incoming forward to its pickup and counts it | `backend/app/listener/pickups.py` `match_forward` |
| Read | The cleanup job reads the copies' message IDs to delete them | `backend/app/listener/pickups.py` `delete_listener_forward_job` |
| Delete | Each tick prunes pickups older than the keep period (a day by default) | `backend/app/listener/pickups.py` `prune` |

## Notes

The unique constraint on `(user_id, chat_id, message_id)` is what makes a post heard twice (live and in catch-up) count once. A pickup skipped because its merchants are expired is kept for the same reason. It is stored with `matched` equal to its message count, so the operator forwarding that post by hand is not taken for the listener. A post that could not be copied is settled the same way, so it is not picked up again. For a Copy, `forwarded_message_ids` holds the marker's ID and then the copy's. `chat_id` repeats the listened channel's `chat_id` without a constraint between them. Migration `0020` backfilled `origin_chat_id` and `origin_message_ids` with raw SQL.
