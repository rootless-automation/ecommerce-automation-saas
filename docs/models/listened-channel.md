# ListenedChannel

**Table:** `listened_channels`  
**Defined in:** `backend/app/models.py` (`ListenedChannel`)

## Purpose

A source channel or group the operator has chosen settings for: listening on or off, its approval mode, and, for a Protected channel (ADR-0013), whether its posts are copied. Rows exist only for chats the operator has set something on; the rest of the account's chats are listed live from Telegram and not stored.

## Fields

"null" means the column is nullable; every other column is `NOT NULL`.

| Field | Type | Constraints | Meaning |
| --- | --- | --- | --- |
| `id` | uuid | PK | |
| `user_id` | uuid | FK `users.id`, indexed, unique with `chat_id` | The operator |
| `chat_id` | bigint | unique with `user_id` | The Bot API's chat ID |
| `title` | varchar(255) | | As Telegram last listed it |
| `username` | varchar(64) | null | Its @username |
| `kind` | varchar(16) | | `ChatKind`: `channel` or `group` |
| `listening` | boolean | default false | Whether posts are picked up |
| `approval_mode` | varchar(32) | default `manual` | `ApprovalMode` for drafts from this channel |
| `last_seen_message_id` | bigint | null | The latest message the listener has handled; catch-up starts after it |
| `protected` | boolean | default false | A Protected channel, as Telegram last said: its owner has "Restrict saving content" on |
| `copy_protected` | boolean | default false | The operator's *Copy protected posts* choice; kept while the channel is not protected |
| `updated_at` | timestamptz | default now, updated on change | |

## Relationships

Many-to-one to [`users`](user.md), `ON DELETE CASCADE`. Referenced by [`listener_pickups.listened_channel_id`](listener-pickup.md) (`ON DELETE CASCADE`) and [`drafts.listened_channel_id`](draft.md) (`ON DELETE SET NULL`).

## Use cases

| Operation | Business action | Where |
| --- | --- | --- |
| Create, Update | The operator switches listening on or off, or sets the approval mode | `backend/app/listener/channels.py` `update_channel` |
| Read, Update | Listing the channels refreshes titles and switches off chats the account has left | `backend/app/listener/channels.py` `list_channels`, `_stored` |
| Update | Keep `protected` as Telegram says: when the chats are listed, with each post heard, and when a forward is refused as restricted. A listening channel that becomes protected without `copy_protected` alerts the operator once | `backend/app/listener/protected.py` `record` |
| Read | Decide whether a pickup is forwarded or sent as a copy, or not picked up at all | `backend/app/listener/pickups.py` `handle_post`, `ForwardLine._send` |
| Read | Load the set of listened chat IDs into the running listener | `backend/app/listener/runtime.py` `_load_chats` |
| Read | Check that a heard post's chat is listened to | `backend/app/listener/pickups.py` `handle_post` |
| Update | Advance `last_seen_message_id` after a post is handled (never backwards) | `backend/app/listener/pickups.py` `mark_seen` |
| Read | Find the channels to catch up and where each left off | `backend/app/listener/catch_up.py` `catch_up` |
| Read | A listened draft takes its channel's approval mode | `backend/app/publishing_settings.py` `approval_mode_for` |
| Read | Name the channel in the review summary and the auto-publish result | `backend/app/review.py` `_listened_title` |
| Update | Registering a chat as a destination channel switches its listening off | `backend/app/channels.py` `register` |

## Notes

No application code deletes these rows. The only raw SQL in application history that reads this table is migration `0020`, which backfilled pickup origins by joining to it.
