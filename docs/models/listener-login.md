# ListenerLogin

**Table:** `listener_logins`  
**Defined in:** `backend/app/models.py` (`ListenerLogin`)

## Purpose

A listener login the operator has started in the portal and not finished: Telegram sent a code, and may have asked for the 2FA password. One per operator; a new start replaces it.

## Fields

"null" means the column is nullable; every other column is `NOT NULL`.

| Field | Type | Constraints | Meaning |
| --- | --- | --- | --- |
| `user_id` | uuid | PK, FK `users.id` | The operator |
| `phone` | varchar(32) | | The phone number, normalised |
| `phone_code_hash` | varchar(255) | | Telegram's handle for the code it sent |
| `secret` | bytea | | The half-logged-in session string, sealed by the vault |
| `step` | varchar(16) | | `LoginStep`: `code` or `password` |
| `expires_at` | timestamptz | | When the login can no longer be continued |

## Relationships

One-to-one with [`users`](user.md), `ON DELETE CASCADE`.

## Use cases

| Operation | Business action | Where |
| --- | --- | --- |
| Create or update | The operator enters a phone number and Telegram sends a code (upsert) | `backend/app/listener/connection.py` `start_login` |
| Read | Load the login waiting for the code or password step, if not expired | `backend/app/listener/connection.py` `_pending`, `_step` |
| Update | The account has 2FA: move to the password step with the new session | `backend/app/listener/connection.py` `submit_code` |
| Delete | The login succeeded | `backend/app/listener/connection.py` `_connect` |
| Delete | The operator cancels, or the login must start again | `backend/app/listener/connection.py` `cancel_login` |
| Delete | Disconnecting also removes any login in progress | `backend/app/listener/connection.py` `disconnect` |

## Notes

An expired login is ignored on read but stays in the table until the next start, success, cancel or disconnect.

The `secret` is not loaded with the row: the model marks it deferred, and reading it from a row loaded without it raises (`backend/app/models.py` `_sealed_secret`). `backend/app/listener/connection.py` asks for it by name where it opens the session (`with_session=True`).
