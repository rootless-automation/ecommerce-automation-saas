# PublishingSettings

**Table:** `publishing_settings`  
**Defined in:** `backend/app/models.py` (`PublishingSettings`)

## Purpose

An operator's publishing settings. No row means every default.

## Fields

"null" means the column is nullable; every other column is `NOT NULL`.

| Field | Type | Constraints | Meaning |
| --- | --- | --- | --- |
| `user_id` | uuid | PK, FK `users.id` | The operator |
| `manual_forward_approval_mode` | varchar(32) | default `manual` | `ApprovalMode` for posts forwarded by hand |
| `catch_up_minutes` | int | default 30 | Catch-up picks up missed posts at most this old |
| `auto_publish_limit` | int | null, default 200 | Drafts auto-published per rolling hour; null means no limit |
| `duplicate_window_hours` | int | null, default 24 | The duplicate window (ADR-0008, ADR-0011): a listened post with the same products as one published or rejected within this many hours is a Duplicate; null switches the check off (`backend/app/duplicates.py` `_decided`) |
| `updated_at` | timestamptz | default now, updated on change | |

## Relationships

One-to-one with [`users`](user.md) (the primary key is the foreign key), `ON DELETE CASCADE`.

## Use cases

| Operation | Business action | Where |
| --- | --- | --- |
| Read | Show the settings in the portal, with defaults when there is no row | `backend/app/publishing_settings.py` `view` |
| Create or update | The operator changes a setting (upsert) | `backend/app/publishing_settings.py` `update` |
| Read | Pick the approval mode for a manually forwarded draft | `backend/app/publishing_settings.py` `approval_mode_for` |
| Read | Read the limit when a draft tries to auto-publish | `backend/app/publishing_settings.py` `take_auto_publish_slot` |
| Read | Read the catch-up window when the listener connects | `backend/app/listener/runtime.py` `_catch_up` |

## Notes

All reads go through `view`. The row is never deleted by the application.
