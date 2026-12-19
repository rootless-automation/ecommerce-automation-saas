# ListenerConnection

**Table:** `listener_connections`  
**Defined in:** `backend/app/models.py` (`ListenerConnection`)

## Purpose

An operator's listener connection: their own Telegram account, which the system uses to read listened channels and forward their posts to the bot (ADR-0005). No row means not connected; disconnecting deletes the row and with it the session.

## Fields

"null" means the column is nullable; every other column is `NOT NULL`.

| Field | Type | Constraints | Meaning |
| --- | --- | --- | --- |
| `id` | uuid | PK | |
| `user_id` | uuid | FK `users.id`, unique | The operator; one listener each |
| `secret` | bytea | | The Telethon session string, sealed by the vault |
| `telegram_user_id` | bigint | unique | The account; one account listens for one operator only |
| `display_name` | varchar(255) | | The account's name |
| `username` | varchar(64) | null | Its @username |
| `status` | varchar(32) | | `ListenerState`: `active` or `expired` |
| `connected_at` | timestamptz | | When this session was connected; also identifies it |
| `last_error` | text | null | Why the session ended |
| `expired_at` | timestamptz | null | When the session was found ended; null while active |
| `alerted_at` | timestamptz | null | When the operator was alerted |
| `last_post_at` | timestamptz | null | When the listener last heard a post in a listened channel |

## Relationships

One-to-one with [`users`](user.md), `ON DELETE CASCADE`.

## Use cases

| Operation | Business action | Where |
| --- | --- | --- |
| Create or update | A finished login stores the new session (upsert per operator) | `backend/app/listener/connection.py` `_connect` |
| Read | Show the listener's status in the portal and the health report | `backend/app/listener/connection.py` `view`, `of_every_operator` |
| Read | Find the operators to start listening for at startup | `backend/app/listener/connection.py` `active_operators` |
| Read | Open the session for a call to Telegram | `backend/app/listener/connection.py` `active_session` |
| Read | Tell whose listener account sent a message to the bot | `backend/app/listener/connection.py` `owner_of_account`, `active_account` |
| Update | Telegram ended the session: mark expired | `backend/app/listener/connection.py` `record_expired` |
| Delete | The operator disconnects | `backend/app/listener/connection.py` `disconnect` |
| Update | Any post heard in a listened channel sets `last_post_at` | `backend/app/listener/pickups.py` `handle_post` |
| Read | Each tick finds expired connections not yet alerted | `backend/app/listener/expiry.py` `queue_unalerted` |
| Read (row lock), Update | The alert job sends one message and sets `alerted_at` | `backend/app/listener/expiry.py` `listener_expiry_alert_job` |

## Notes

The session string gives full control of the Telegram account, so it is never stored in the clear or returned. The unique constraint on `telegram_user_id` is also what resolves two operators connecting the same account at once.

The `secret` is not loaded with the row: the model marks it deferred, and reading it from a row loaded without it raises (`backend/app/models.py` `_sealed_secret`). `backend/app/listener/connection.py` asks for it by name where it opens the session (`with_session=True`).
