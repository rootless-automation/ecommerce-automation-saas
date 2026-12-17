# Database models

Index of the 22 database models, all defined in `backend/app/models.py`. One file per model, kept flat: the project defines every model in that one module and one schema, so there is no grouping of its own to follow.

| Model | Table | Purpose |
| --- | --- | --- |
| [AccessRequest](access-request.md) | `access_requests` | Someone asking, from the portal's login page, to be allowlisted. |
| [AffiliateLinkCache](affiliate-link-cache.md) | `affiliate_link_cache` | An operator's affiliate link for a product, reused until it expires so the merchant is asked as little as possible. |
| [AllowlistEntry](allowlist-entry.md) | `allowlist` | Telegram user IDs allowed to use the product before sign-up opens. |
| [AutoPublishEvent](auto-publish-event.md) | `auto_publish_events` | A record that one of the operator's drafts started auto-publishing. |
| [Channel](channel.md) | `channels` | A destination channel: a Telegram channel the operator owns, where the bot publishes. |
| [ConnectionExpiry](connection-expiry.md) | `connection_expiries` | A history row written each time a merchant connection is found expired: how long its credentials lasted, to learn how long the merchant's logins last. |
| [Delivery](delivery.md) | `deliveries` | One attempt to publish one draft to one destination channel. |
| [Draft](draft.md) | `drafts` | A forwarded or listened post waiting to be converted, reviewed and published. |
| [LinkResultRow](link-result-row.md) | `link_results` | What the link pipeline made of one link in a draft: what it is, where it sits in the post, and its affiliate link or failure reason. |
| [ListenedChannel](listened-channel.md) | `listened_channels` | A source channel or group the operator has chosen settings for: listening on or off, and its approval mode. |
| [ListenerConnection](listener-connection.md) | `listener_connections` | An operator's listener connection: their own Telegram account, which the system uses to read listened channels and forward their posts to the bot. |
| [ListenerLogin](listener-login.md) | `listener_logins` | A listener login the operator has started in the portal and not finished: Telegram sent a code, and may have asked for the 2FA password. |
| [ListenerPickup](listener-pickup.md) | `listener_pickups` | A post the listener picked up in a listened channel and forwarded to the bot. |
| [LoginIdentity](login-identity.md) | `login_identities` | Maps an external login (`provider`, `provider_user_id`) to a user. |
| [MasterChannel](master-channel.md) | `master_channels` | An operator's master channel: their own private channel that the bot posts every draft into, where it is reviewed. |
| [MerchantConnection](merchant-connection.md) | `merchant_connections` | An operator's access to one merchant's link generator (a dashboard session for Daraz, an API key for Cartup), used to generate affiliate links as them. |
| [PortalSession](portal-session.md) | `portal_sessions` | A logged-in portal session. |
| [PublishingSettings](publishing-settings.md) | `publishing_settings` | An operator's publishing settings. |
| [RememberedPost](remembered-post.md) | `remembered_posts` | The products of a post that became a draft, kept after the draft is deleted so that a later listened post with the same ones is spotted as a Duplicate. |
| [TelegramUpdate](telegram-update.md) | `telegram_updates` | A Telegram update the webhook has acted on, kept to recognise redeliveries. |
| [UsedTelegramLogin](used-telegram-login.md) | `used_telegram_logins` | Login Widget data already used to log in, kept until it would expire anyway, so a captured copy cannot open another session. |
| [User](user.md) | `users` | An operator. |
