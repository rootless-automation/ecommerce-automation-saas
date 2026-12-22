# ER diagrams

The PostgreSQL schema of the backend, taken from the SQLAlchemy models in `backend/app/models.py` (22 tables, Alembic head `0027`). The overview shows every table with its key columns only; the four domain diagrams after it show every column.

Reading the columns: `PK` primary key, `FK` foreign key, `UK` unique on its own. A composite unique constraint is named in the column comment instead. A comment starting `null` means the column is nullable; every other column is `NOT NULL`.

- [Overview: all tables](#overview-all-tables)
- [Identity and access](#identity-and-access)
- [Drafts, links and publishing](#drafts-links-and-publishing)
- [Merchant connections](#merchant-connections)
- [Listening](#listening)
- [Enum values](#enum-values)
- [Notes](#notes)

## Overview: all tables

Every operator-owned table references `users` by `user_id` (ADR-0003), so `users` is the hub. Three tables have no foreign keys at all.

```mermaid
erDiagram
    users {
        uuid id PK
    }
    login_identities {
        uuid id PK
        uuid user_id FK
    }
    portal_sessions {
        varchar(64) token_hash PK
        uuid user_id FK
    }
    allowlist {
        bigint telegram_user_id PK
    }
    access_requests {
        bigint telegram_user_id PK
    }
    used_telegram_logins {
        varchar(64) hash PK
    }
    drafts {
        uuid id PK
        uuid user_id FK
        uuid listened_channel_id FK "null"
    }
    link_results {
        uuid id PK
        uuid draft_id FK
    }
    affiliate_link_cache {
        uuid id PK
        uuid user_id FK
    }
    telegram_updates {
        bigint update_id PK
        uuid draft_id FK "null"
    }
    channels {
        uuid id PK
        uuid user_id FK
    }
    master_channels {
        uuid id PK
        uuid user_id FK "unique"
    }
    deliveries {
        uuid id PK
        uuid draft_id FK
        uuid channel_id FK "null"
    }
    publishing_settings {
        uuid user_id PK, FK
    }
    auto_publish_events {
        uuid id PK
        uuid user_id FK
    }
    remembered_posts {
        uuid id PK
        uuid user_id FK
        uuid draft_id FK "null"
    }
    merchant_connections {
        uuid id PK
        uuid user_id FK
    }
    connection_expiries {
        uuid id PK
        uuid user_id FK
    }
    listener_connections {
        uuid id PK
        uuid user_id FK, UK
    }
    listener_logins {
        uuid user_id PK, FK
    }
    listened_channels {
        uuid id PK
        uuid user_id FK
    }
    listener_pickups {
        uuid id PK
        uuid user_id FK
        uuid listened_channel_id FK
    }

    users ||--o{ login_identities : "logs in with"
    users ||--o{ portal_sessions : "has"
    users ||--o{ drafts : "owns"
    users ||--o{ affiliate_link_cache : "caches"
    users ||--o{ channels : "publishes to"
    users ||--o| master_channels : "reviews in"
    users ||--o| publishing_settings : "configures"
    users ||--o{ auto_publish_events : "counts"
    users ||--o{ remembered_posts : "remembers"
    drafts |o--o| remembered_posts : "is remembered as"
    users ||--o{ merchant_connections : "connects"
    users ||--o{ connection_expiries : "records"
    users ||--o| listener_connections : "listens with"
    users ||--o| listener_logins : "is logging in"
    users ||--o{ listened_channels : "sets up"
    users ||--o{ listener_pickups : "owns"
    drafts ||--o{ link_results : "has"
    drafts ||--o{ deliveries : "is sent as"
    drafts |o--o{ telegram_updates : "came from"
    channels |o--o{ deliveries : "receives"
    listened_channels |o--o{ drafts : "is source of"
    listened_channels ||--o{ listener_pickups : "is picked up from"
```

## Identity and access

Who an operator is, how they log in to the portal, and who is allowed in. `allowlist`, `access_requests` and `used_telegram_logins` are keyed by Telegram values and reference no other table.

```mermaid
erDiagram
    users {
        uuid id PK
        varchar(200) display_name
        varchar(64) timezone "default Asia/Dhaka"
        timestamptz master_channel_alerted_at "null"
        timestamptz created_at
    }
    login_identities {
        uuid id PK
        uuid user_id FK
        varchar(32) provider "unique with provider_user_id"
        varchar(64) provider_user_id "unique with provider"
        timestamptz created_at
    }
    portal_sessions {
        varchar(64) token_hash PK "hash of the cookie token"
        uuid user_id FK
        varchar(64) csrf_token
        timestamptz created_at
        timestamptz expires_at
    }
    used_telegram_logins {
        varchar(64) hash PK "Login Widget data already used"
        timestamptz expires_at
    }
    allowlist {
        bigint telegram_user_id PK
        timestamptz created_at
    }
    access_requests {
        bigint telegram_user_id PK
        timestamptz requested_at
        timestamptz notified_at "null"
    }

    users ||--o{ login_identities : "logs in with"
    users ||--o{ portal_sessions : "has"
```

## Drafts, links and publishing

The main flow: a forwarded or listened post becomes a draft, its links are processed, and it is delivered to the operator's destination channels. `listened_channels` appears with its keys only; its columns are in [Listening](#listening).

```mermaid
erDiagram
    users {
        uuid id PK
    }
    listened_channels {
        uuid id PK
        uuid user_id FK
    }
    drafts {
        uuid id PK
        uuid user_id FK
        bigint operator_chat_id
        bigint review_chat_id "null until posted"
        jsonb forwarded_content
        jsonb processed_content "null"
        jsonb publishable_content "null"
        varchar(32) status "DraftStatus"
        jsonb preview_message_ids "default []"
        varchar(64) media_group_id "null; unique with user_id while collecting"
        jsonb album_parts "default []"
        timestamptz last_part_at "null"
        uuid listened_channel_id FK "null"
        varchar(32) approval_mode "ApprovalMode, default manual"
        varchar(255) auto_published_from "null"
        varchar(255) review_note "null; duplicate and limit notes"
        boolean hand_edited "default false"
        boolean duplicate "default false"
        bigint summary_message_id "null"
        bigint ack_message_id "null"
        timestamptz created_at
        timestamptz updated_at
    }
    link_results {
        uuid id PK
        uuid draft_id FK "unique with position"
        int position "unique with draft_id"
        jsonb location
        text original_url
        text resolved_url "null"
        varchar(32) merchant "null"
        varchar(100) product_key "null"
        text clean_url "null"
        text affiliate_url "null"
        varchar(32) status "LinkStatus"
        text error "null"
    }
    affiliate_link_cache {
        uuid id PK
        uuid user_id FK "unique with product_key"
        varchar(100) product_key "unique with user_id"
        text affiliate_url
        timestamptz expires_at
    }
    telegram_updates {
        bigint update_id PK "Telegram's ID, not generated"
        timestamptz received_at
        uuid draft_id FK "null"
    }
    channels {
        uuid id PK
        uuid user_id FK "unique with chat_id"
        bigint chat_id "unique with user_id"
        varchar(255) title
        varchar(64) username "null"
        varchar(32) status "ChannelStatus"
        timestamptz last_checked_at
        timestamptz created_at
    }
    master_channels {
        uuid id PK
        uuid user_id FK "unique"
        bigint chat_id
        varchar(255) title
        varchar(64) username "null"
        varchar(32) status "ChannelStatus, also public"
        timestamptz last_checked_at
        timestamptz created_at
    }
    deliveries {
        uuid id PK
        uuid draft_id FK "unique with channel_id"
        uuid channel_id FK "null; unique with draft_id"
        varchar(300) channel_name
        int position
        varchar(32) status "DeliveryStatus"
        timestamptz claimed_at "null"
        jsonb message_ids "default []"
        int attempts "default 0"
        text last_error "null"
        timestamptz created_at
    }
    publishing_settings {
        uuid user_id PK, FK
        varchar(32) manual_forward_approval_mode "ApprovalMode, default manual"
        int catch_up_minutes "default 30"
        int auto_publish_limit "null = no limit; default 200"
        int duplicate_window_hours "null = off; default 24"
        timestamptz updated_at
    }
    auto_publish_events {
        uuid id PK
        uuid user_id FK
        timestamptz at
    }
    remembered_posts {
        uuid id PK
        uuid user_id FK
        varchar(64) fingerprint "hash of the post's product keys"
        uuid draft_id FK "null once the draft is deleted"
        varchar(255) source "null for a hand forward"
        timestamptz arrived_at
        varchar(32) outcome "Outcome, default waiting"
        timestamptz decided_at "null while waiting"
    }

    users ||--o{ drafts : "owns"
    users ||--o{ affiliate_link_cache : "caches"
    users ||--o{ channels : "publishes to"
    users ||--o| master_channels : "reviews in"
    users ||--o| publishing_settings : "configures"
    users ||--o{ auto_publish_events : "counts"
    users ||--o{ remembered_posts : "remembers"
    drafts |o--o| remembered_posts : "is remembered as"
    users ||--o{ listened_channels : "sets up"
    listened_channels |o--o{ drafts : "is source of"
    drafts ||--o{ link_results : "has"
    drafts ||--o{ deliveries : "is sent as"
    drafts |o--o{ telegram_updates : "came from"
    channels |o--o{ deliveries : "receives"
```

## Merchant connections

An operator's access to a merchant's link generator (Daraz dashboard cookies, or a Cartup API key), and a history of how long each set of credentials lasted.

```mermaid
erDiagram
    users {
        uuid id PK
    }
    merchant_connections {
        uuid id PK
        uuid user_id FK "unique with merchant"
        varchar(32) merchant "unique with user_id"
        bytea secret "sealed by app.vault; loaded only when asked for"
        varchar(32) status "ConnectionState"
        timestamptz connected_at
        timestamptz last_verified_at "null"
        text last_error "null"
        timestamptz last_checked_at "null"
        timestamptz expired_at "null"
        timestamptz alerted_at "null"
        int skipped_while_expired "default 0"
    }
    connection_expiries {
        uuid id PK
        uuid user_id FK
        varchar(32) merchant
        timestamptz connected_at
        timestamptz expired_at
    }

    users ||--o{ merchant_connections : "connects"
    users ||--o{ connection_expiries : "records"
```

## Listening

The operator's own Telegram account (the listener connection, ADR-0005) reads the channels they chose and forwards new posts to the bot, or sends them as copies when the channel is protected (ADR-0013). Each post sent is recorded as a pickup so the webhook can tell it from a manual forward.

```mermaid
erDiagram
    users {
        uuid id PK
    }
    listener_connections {
        uuid id PK
        uuid user_id FK, UK
        bytea secret "sealed by app.vault"
        bigint telegram_user_id UK
        varchar(255) display_name
        varchar(64) username "null"
        varchar(32) status "ListenerState"
        timestamptz connected_at
        text last_error "null"
        timestamptz expired_at "null"
        timestamptz alerted_at "null"
        timestamptz last_post_at "null"
    }
    listener_logins {
        uuid user_id PK, FK
        varchar(32) phone
        varchar(255) phone_code_hash
        bytea secret "sealed by app.vault"
        varchar(16) step "LoginStep"
        timestamptz expires_at
    }
    listened_channels {
        uuid id PK
        uuid user_id FK "unique with chat_id"
        bigint chat_id "unique with user_id"
        varchar(255) title
        varchar(64) username "null"
        varchar(16) kind "ChatKind: channel or group"
        boolean listening "default false"
        varchar(32) approval_mode "ApprovalMode, default manual"
        bigint last_seen_message_id "null"
        boolean protected "default false; as Telegram last said"
        boolean copy_protected "default false; the operator's choice"
        timestamptz updated_at
    }
    listener_pickups {
        uuid id PK
        uuid user_id FK "unique with chat_id, message_id"
        uuid listened_channel_id FK
        bigint chat_id "unique with user_id, message_id"
        bigint message_id "unique with user_id, chat_id"
        jsonb message_ids
        bigint origin_chat_id "null"
        jsonb origin_message_ids "null"
        bigint origin_date "Unix seconds"
        jsonb forwarded_message_ids "default []"
        timestamptz picked_up_at
        timestamptz attempted_at
        int matched "default 0"
        varchar(64) copy_token "null; set when sent as a copy"
    }
    drafts {
        uuid id PK
        uuid user_id FK
        uuid listened_channel_id FK "null"
    }

    users ||--o| listener_connections : "listens with"
    users ||--o| listener_logins : "is logging in"
    users ||--o{ listened_channels : "sets up"
    users ||--o{ listener_pickups : "owns"
    users ||--o{ drafts : "owns"
    listened_channels ||--o{ listener_pickups : "is picked up from"
    listened_channels |o--o{ drafts : "is source of"
```

## Enum values

No column is a database enum: each is a `varchar` holding the value of a Python `StrEnum`.

| Column | Enum | Values |
|---|---|---|
| `drafts.status` | `app.drafts.DraftStatus` | `collecting`, `converting`, `held`, `ready`, `publishing`, and the final states `published`, `partially_published`, `failed`, `unconfirmed`, `rejected` |
| `drafts.approval_mode`, `listened_channels.approval_mode`, `publishing_settings.manual_forward_approval_mode` | `app.publishing_settings.ApprovalMode` | `manual`, `auto_when_clean` |
| `remembered_posts.outcome` | `app.duplicates.Outcome` | `waiting`, `publishing`, `published`, `partially_published`, `unconfirmed`, `rejected`, `failed`, `skipped` |
| `link_results.status` | `app.links.pipeline.LinkStatus` | `pending`, `converted`, `cached`, `failed` for product, page and shop links; `unresolved`, `other`, `removed`, `freebie`, `social` for the rest |
| `channels.status`, `master_channels.status` | `app.channels.ChannelStatus` | `ok`, `bot_not_admin`, `unreachable`, and for a master channel only `public` |
| `deliveries.status` | `app.publishing.DeliveryStatus` | `queued`, `sending`, `sent`, `unknown`, `failed` |
| `merchant_connections.status` | `app.connections.ConnectionState` | `active`, `expired` |
| `listener_connections.status` | `app.listener.connection.ListenerState` | `active`, `expired` |
| `listener_logins.step` | `app.listener.connection.LoginStep` | `code`, `password` |
| `listened_channels.kind` | `app.listener.mtproto.ChatKind` | `channel`, `group` |

`ConnectionState` and `ListenerState` also define `not_connected`, and `ChatKind` defines `private`; none of the three is stored. Not connected means no row, and private chats are never listened to. The final draft statuses are never stored on `drafts` either: the row is deleted as it finishes, and the outcome is kept on its remembered post.

## Notes

**Delete rules.** Every `user_id` foreign key is `ON DELETE CASCADE`, as are `link_results.draft_id`, `deliveries.draft_id` and `listener_pickups.listened_channel_id`. Four foreign keys are `ON DELETE SET NULL`, which is why they are nullable and drawn as optional: `deliveries.channel_id`, `drafts.listened_channel_id`, `telegram_updates.draft_id` and `remembered_posts.draft_id`.

**Partial unique index.** `uq_drafts_collecting_album` on `drafts (user_id, media_group_id)` applies only `WHERE status = 'collecting'`: one collecting draft per operator and album.

**Other indexes.** `user_id` is indexed on `drafts`, `portal_sessions`, `channels`, `merchant_connections`, `connection_expiries`, `listened_channels` and `listener_pickups`. Also indexed: `used_telegram_logins.expires_at`, `listener_pickups.picked_up_at`, `remembered_posts.draft_id`, `remembered_posts (user_id, fingerprint, arrived_at)` and `auto_publish_events (user_id, at)`.

**Links by value, not by foreign key.** These are deliberately not drawn as relationships:

- `allowlist.telegram_user_id`, `access_requests.telegram_user_id` and `listener_connections.telegram_user_id` are Telegram user IDs, matched to `login_identities.provider_user_id` in code only.
- `connection_expiries (user_id, merchant)` names a merchant connection but does not reference it, so the history survives a disconnect.
- `link_results.product_key` and `affiliate_link_cache.product_key` identify the same product, page or shop without a constraint between them. `remembered_posts.fingerprint` is a hash of a post's set of those keys.
- `listener_pickups.copy_token` is the token in the marker message a copy replies to; the webhook finds the pickup by it.
- `listener_pickups.chat_id` repeats the listened channel's `chat_id`.

**Short-lived rows.** Drafts are deleted once finished (with their link results and deliveries), listener pickups are pruned after a day, auto-publish events are kept an hour, and remembered posts a week, so most of these relationships hold only while a post is in flight.

**Sealed secrets.** The `secret` columns of `merchant_connections`, `listener_connections` and `listener_logins` are deferred in the models: a row read for its status carries no secret, and a query has to name the column to get it.

**Simplified.** JSONB columns are shown as `jsonb` without their inner shape; the models' comments name the Python type each one serialises. The Alembic bookkeeping table `alembic_version` is left out.
