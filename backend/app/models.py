import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, MappedColumn, mapped_column


class Base(DeclarativeBase):
    pass


def _sealed_secret() -> MappedColumn[bytes]:
    """A column holding a secret sealed by app.vault. It is left out when its row is
    loaded, and reading it from such a row raises: a query has to ask for it by name
    (`undefer`, or selecting the column). A Daraz session is about 19 KB, most rows are
    read for their status, and what the database sends is counted against its plan's
    egress (docs/research/database-egress-after-the-health-check-fix.md)."""
    return mapped_column(LargeBinary, deferred=True, deferred_raiseload=True)


class User(Base):
    """An operator. Every operator-owned table references this by `user_id` (ADR-0003)."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    display_name: Mapped[str] = mapped_column(String(200))
    timezone: Mapped[str] = mapped_column(String(64), server_default="Asia/Dhaka")
    # When the operator was told that drafts are held because they have no usable master
    # channel: one alert per outage. Null while it works (app.master_channel).
    master_channel_alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LoginIdentity(Base):
    """Maps (provider, provider_user_id) to a user (ADR-0004)."""

    __tablename__ = "login_identities"
    __table_args__ = (UniqueConstraint("provider", "provider_user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(32))
    provider_user_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AllowlistEntry(Base):
    """Telegram user IDs allowed to use the product before sign-up opens."""

    __tablename__ = "allowlist"

    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AccessRequest(Base):
    """Someone asking, from the portal's login page, to be allowlisted. The Telegram ID is
    typed in, not proven: the system owner decides. Removed once the ID is allowlisted."""

    __tablename__ = "access_requests"

    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # When the system owner was told about it: one message per request.
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Draft(Base):
    __tablename__ = "drafts"
    __table_args__ = (
        Index(
            "uq_drafts_collecting_album",
            "user_id",
            "media_group_id",
            unique=True,
            postgresql_where=text("status = 'collecting'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # The operator's private chat with the bot: where alerts about the draft go.
    operator_chat_id: Mapped[int] = mapped_column(BigInteger)
    # The chat the draft's post and review summary are in: the operator's master channel
    # as it was when the draft was first posted (ADR-0006). Null until then, and while
    # the draft is held. The operator chat for drafts shown there before master channels.
    review_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    # ForwardedContent.to_json() (app/telegram/updates.py)
    forwarded_content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # The post once its links are processed, with merchant links still as forwarded (same
    # shape). Null until then; the draft's link results are stored with it, their
    # locations in this content.
    processed_content: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # The post as it will be published, its merchant links converted (same shape): what
    # the preview shows. Null until the links are converted.
    publishable_content: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(32))
    preview_message_ids: Mapped[list[int]] = mapped_column(JSONB, server_default="[]")
    # Albums: the media group the parts share, the parts received so far as
    # [{"message_id", "content": ForwardedContent.to_json()}], and when the last came.
    # One collecting draft per operator and media group (a partial unique index).
    media_group_id: Mapped[str | None] = mapped_column(String(64))
    album_parts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    last_part_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The listened channel the post was picked up from; null for a post the operator
    # forwarded by hand.
    listened_channel_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("listened_channels.id", ondelete="SET NULL")
    )
    # app.publishing_settings.ApprovalMode, fixed when the draft is recorded: its listened
    # channel's mode, or the operator's manual-forward mode.
    approval_mode: Mapped[str] = mapped_column(String(32), server_default="manual")
    # Set when the draft starts auto-publishing, without review: where it came from, as
    # its result line names it (the listened channel's title then, or "your forward").
    auto_published_from: Mapped[str | None] = mapped_column(String(255))
    # Lines for the top of the review summary: that a post with the same products was
    # decided (app.duplicates), and why an auto draft waits for review.
    review_note: Mapped[str | None] = mapped_column(String(255))
    # Someone edited the draft's post in the master channel while it waited: the edited
    # post (`publishable_content`) is published as it is, and its links aren't retried.
    hand_edited: Mapped[bool] = mapped_column(Boolean, server_default=false())
    # A Duplicate (ADR-0008, ADR-0011): a listened post with the same products as one
    # decided recently. Not a clean draft, so it never auto-publishes; `review_note`
    # names the decided post.
    duplicate: Mapped[bool] = mapped_column(Boolean, server_default=false())
    # The message under the preview with the review buttons, edited with the result.
    summary_message_id: Mapped[int | None] = mapped_column(BigInteger)
    # "Converting…", sent when work on the draft starts; deleted once the preview is up.
    ack_message_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class LinkResultRow(Base):
    """What the link pipeline made of one link in a draft (app.links.pipeline.LinkResult).
    Deleted with the draft."""

    __tablename__ = "link_results"
    __table_args__ = (UniqueConstraint("draft_id", "position"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    draft_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("drafts.id", ondelete="CASCADE"))
    # The link's place among the draft's links, in reading order.
    position: Mapped[int] = mapped_column(Integer)
    # app.links.content.Location.to_json()
    location: Mapped[dict[str, Any]] = mapped_column(JSONB)
    original_url: Mapped[str] = mapped_column(Text)
    resolved_url: Mapped[str | None] = mapped_column(Text)
    merchant: Mapped[str | None] = mapped_column(String(32))
    product_key: Mapped[str | None] = mapped_column(String(100))
    clean_url: Mapped[str | None] = mapped_column(Text)
    affiliate_url: Mapped[str | None] = mapped_column(Text)
    # app.links.pipeline.LinkStatus
    status: Mapped[str] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text)


class AffiliateLinkCache(Base):
    """An operator's affiliate link for a product, reused until it expires so the
    merchant is asked as little as possible. Never shared between operators."""

    __tablename__ = "affiliate_link_cache"
    __table_args__ = (UniqueConstraint("user_id", "product_key"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    product_key: Mapped[str] = mapped_column(String(100))
    affiliate_url: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TelegramUpdate(Base):
    """A Telegram update the webhook has acted on, kept to recognise redeliveries.

    Telegram reuses update IDs after a quiet week, so a row only marks a redelivery while
    it is younger than the dedup window; an older row is claimed afresh by the new update.
    """

    __tablename__ = "telegram_updates"

    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    draft_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("drafts.id", ondelete="SET NULL"))


class PortalSession(Base):
    """A logged-in portal session. The cookie holds a random token; only its hash is
    stored, so a database leak does not expose live sessions."""

    __tablename__ = "portal_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class UsedTelegramLogin(Base):
    """Login Widget data already used to log in, kept until it would expire anyway, so a
    captured copy cannot open another session."""

    __tablename__ = "used_telegram_logins"

    hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Channel(Base):
    """A destination channel: a Telegram channel the operator owns, where the bot publishes."""

    __tablename__ = "channels"
    __table_args__ = (UniqueConstraint("user_id", "chat_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    chat_id: Mapped[int] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(String(255))
    username: Mapped[str | None] = mapped_column(String(64))
    # app.channels.ChannelStatus
    status: Mapped[str] = mapped_column(String(32))
    last_checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MasterChannel(Base):
    """An operator's master channel: their own private channel that the bot posts every
    draft into, where it is reviewed (ADR-0006). At most one per operator."""

    __tablename__ = "master_channels"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    chat_id: Mapped[int] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(String(255))
    username: Mapped[str | None] = mapped_column(String(64))
    # app.channels.ChannelStatus
    status: Mapped[str] = mapped_column(String(32))
    last_checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Delivery(Base):
    """One attempt to publish one draft to one destination channel. Unique on (draft,
    channel), so a draft is never delivered twice to the same channel."""

    __tablename__ = "deliveries"
    __table_args__ = (UniqueConstraint("draft_id", "channel_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    draft_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("drafts.id", ondelete="CASCADE"))
    # Null once the operator removes the channel; the delivery keeps what it needs to
    # report the result.
    channel_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("channels.id", ondelete="SET NULL")
    )
    channel_name: Mapped[str] = mapped_column(String(300))
    # The channel's place among the operator's channels: the order of sends and of the
    # result lines.
    position: Mapped[int] = mapped_column(Integer)
    # app.publishing.DeliveryStatus
    status: Mapped[str] = mapped_column(String(32))
    # When the latest send started (status became `sending`).
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    message_ids: Mapped[list[int]] = mapped_column(JSONB, server_default="[]")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MerchantConnection(Base):
    """An operator's merchant connection: their logged-in access to one merchant's
    affiliate dashboard. No row means not connected; disconnecting deletes the row and
    with it the secret."""

    __tablename__ = "merchant_connections"
    __table_args__ = (UniqueConstraint("user_id", "merchant"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    merchant: Mapped[str] = mapped_column(String(32))
    # The adapter's credentials as JSON, sealed by app.vault (never stored in the clear).
    # Not loaded with the row (see _sealed_secret): app.connections reads it.
    secret: Mapped[bytes] = _sealed_secret()
    # app.connections.ConnectionState (active / expired)
    status: Mapped[str] = mapped_column(String(32))
    # When the current credentials were saved.
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # When the merchant last accepted them (a link made with them).
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    # When the session check last found them working.
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When they were found expired (null while active).
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the operator was alerted that they expired: one alert until new credentials.
    alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Listened posts skipped while expired (all their merchant links this merchant's):
    # told to the operator, and reset, once the connection works again.
    skipped_while_expired: Mapped[int] = mapped_column(Integer, server_default="0")


class ConnectionExpiry(Base):
    """A merchant connection found expired: how long its credentials lasted, to learn
    how long the merchant's logins last. Kept when the credentials are replaced or wiped."""

    __tablename__ = "connection_expiries"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    merchant: Mapped[str] = mapped_column(String(32))
    # When the expired credentials were saved, and when they were found expired.
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ListenerConnection(Base):
    """An operator's listener connection: their own Telegram account, which the system
    uses to read listened channels and forward their posts to the bot (ADR-0005). No row
    means not connected; disconnecting deletes the row and with it the session."""

    __tablename__ = "listener_connections"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    # The Telethon session string, sealed by app.vault: it gives full control of the
    # account, so it is never stored in the clear or returned.
    secret: Mapped[bytes] = _sealed_secret()
    # The account: one Telegram account listens for one operator only.
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    display_name: Mapped[str] = mapped_column(String(255))
    username: Mapped[str | None] = mapped_column(String(64))
    # app.listener.connection.ListenerState (active / expired)
    status: Mapped[str] = mapped_column(String(32))
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    # When the session was found expired (null while active), and when the operator was
    # alerted: one alert until they connect again.
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the listener last received a post from a listened channel.
    last_post_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ListenerLogin(Base):
    """A listener login the operator has started in the portal and not finished: Telegram
    sent a code, and maybe asked for the 2FA password. One per operator; a new start
    replaces it. Removed when it succeeds, is cancelled, or must start again."""

    __tablename__ = "listener_logins"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    phone: Mapped[str] = mapped_column(String(32))
    phone_code_hash: Mapped[str] = mapped_column(String(255))
    # The half-logged-in session string between steps, sealed by app.vault.
    secret: Mapped[bytes] = _sealed_secret()
    # app.listener.connection.LoginStep (code / password)
    step: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ListenedChannel(Base):
    """A source channel (or group) the operator has chosen settings for: listening on or
    off, and its approval mode. Rows exist only for chats the operator has set something
    on; the rest of the account's chats are listed live from Telegram and not stored."""

    __tablename__ = "listened_channels"
    __table_args__ = (UniqueConstraint("user_id", "chat_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # The Bot API's chat ID: stable when the title or username changes.
    chat_id: Mapped[int] = mapped_column(BigInteger)
    # As Telegram last listed them (shown while the account is no longer in the chat).
    title: Mapped[str] = mapped_column(String(255))
    username: Mapped[str | None] = mapped_column(String(64))
    # app.listener.mtproto.ChatKind (channel / group; never private)
    kind: Mapped[str] = mapped_column(String(16))
    listening: Mapped[bool] = mapped_column(Boolean, server_default=false())
    # app.publishing_settings.ApprovalMode (manual / auto_when_clean)
    approval_mode: Mapped[str] = mapped_column(String(32), server_default="manual")
    # The latest of the chat's messages the listener has handled: catch-up after downtime
    # starts after it. Set to the chat's latest message when first switched on (no
    # backlog); null until then.
    last_seen_message_id: Mapped[int | None] = mapped_column(BigInteger)
    # A Protected channel (ADR-0013), as Telegram last said: its owner has "Restrict
    # saving content" on, so its posts can't be forwarded.
    protected: Mapped[bool] = mapped_column(Boolean, server_default=false())
    # The operator's "Copy protected posts" choice: while the channel is protected, its
    # posts go to the bot as copies. Kept while it is not protected.
    copy_protected: Mapped[bool] = mapped_column(Boolean, server_default=false())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ListenerPickup(Base):
    """A post the listener picked up in a listened channel and forwarded to the bot: how
    the webhook tells the listener's forwards (and their channel) from the operator's own,
    and which messages to delete from the listener's chat with the bot. Pruned after a day."""

    __tablename__ = "listener_pickups"
    __table_args__ = (UniqueConstraint("user_id", "chat_id", "message_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    listened_channel_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("listened_channels.id", ondelete="CASCADE")
    )
    chat_id: Mapped[int] = mapped_column(BigInteger)
    # The post's first message, and all of them (an album has several).
    message_id: Mapped[int] = mapped_column(BigInteger)
    message_ids: Mapped[list[int]] = mapped_column(JSONB)
    # The origin the bot sees on the forward. A channel post: that channel and its message
    # IDs (the listened channel's own, or, for a repost, the channel it came from). None
    # when the forward carries only a date: a group's post, or a repost of a person.
    origin_chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    origin_message_ids: Mapped[list[int] | None] = mapped_column(JSONB, nullable=True)
    # The origin's date (Unix seconds): all a date-only origin has.
    origin_date: Mapped[int] = mapped_column(BigInteger)
    # The forward's messages in the listener's chat with the bot.
    forwarded_message_ids: Mapped[list[int]] = mapped_column(JSONB, server_default="[]")
    picked_up_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    # When the latest forward attempt started: forwards reaching the bot are matched to
    # it for a while after (a FloodWait can delay the forward well past the pickup).
    attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # How many of the post's messages the bot has received as the listener's forwards.
    # Each is matched once, so the operator forwarding the same post by hand later (from
    # their own account, also the listener) is not taken for the listener.
    matched: Mapped[int] = mapped_column(Integer, server_default="0")
    # Set when the post goes to the bot as a Copy (ADR-0013): the token in the marker
    # message the copy replies to, by which the webhook finds this pickup.
    copy_token: Mapped[str | None] = mapped_column(String(64), nullable=True)


class PublishingSettings(Base):
    """An operator's publishing settings. No row means every default."""

    __tablename__ = "publishing_settings"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # app.publishing_settings.ApprovalMode for posts the operator forwards by hand.
    manual_forward_approval_mode: Mapped[str] = mapped_column(String(32), server_default="manual")
    # Catch-up after downtime picks up missed posts at most this many minutes old.
    catch_up_minutes: Mapped[int] = mapped_column(Integer, server_default="30")
    # At most this many drafts auto-published per rolling hour; null for no limit.
    auto_publish_limit: Mapped[int | None] = mapped_column(Integer, server_default="200")
    # The duplicate window (ADR-0008): a listened post with the same products as one that
    # arrived within this many hours is a Duplicate; null switches the check off.
    duplicate_window_hours: Mapped[int | None] = mapped_column(Integer, server_default="24")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AutoPublishEvent(Base):
    """A draft of the operator's started auto-publishing. Drafts are deleted once
    finished, so the auto-publish limit counts these; kept an hour."""

    __tablename__ = "auto_publish_events"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_auto_publish_events_user_at", "user_id", "at"),)


class RememberedPost(Base):
    """The products of a post that became a draft, kept after the draft is deleted so
    that a later listened post with the same ones is spotted as a Duplicate (ADR-0008).
    One row per post with product keys, hand forwards included; pruned after a week."""

    __tablename__ = "remembered_posts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # A hash of the post's set of product keys (app.duplicates.fingerprint).
    fingerprint: Mapped[str] = mapped_column(String(64))
    # The post's draft, while it exists: how its outcome finds this row.
    draft_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("drafts.id", ondelete="SET NULL"), index=True
    )
    # The listened channel's title when the post was picked up; null for a hand forward.
    source: Mapped[str | None] = mapped_column(String(255))
    # When the post's draft was recorded.
    arrived_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # app.duplicates.Outcome: waiting until the draft starts publishing or is rejected.
    outcome: Mapped[str] = mapped_column(String(32), server_default="waiting")
    # When the draft started publishing, then when it finished: the duplicate window runs
    # from here (ADR-0011). Null while it waits.
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_remembered_posts_user_fingerprint", "user_id", "fingerprint", "arrived_at"),
    )
