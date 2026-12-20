from typing import Self

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The job queues, each with a worker of its own (app/jobs.py).
JOB_QUEUE_COUNT = 4


class DatabaseSettings(BaseSettings):
    """Just the database connection, for tools (migrations) that need nothing else."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str


class Settings(DatabaseSettings):
    # Database connections this process may hold. The app's pool (pool size plus
    # overflow), the job queue's pool, and one LISTEN connection per job queue (four)
    # when `jobs_listen_notify` is on: together they must fit in
    # `database_connection_limit`, which is the pool size of the Supabase pooler
    # (Database settings → Connection pooling). Over it, the pooler refuses connections.
    # The defaults add up to 14 of the pooler's 15: the rest is for the migrations and
    # the CLI.
    database_pool_size: int = 5
    database_max_overflow: int = 2
    # A request or job that waits this long for a connection of the app's pool fails,
    # with an error that names the pool's size.
    database_pool_timeout_seconds: float = 15.0
    jobs_pool_size: int = 3
    database_connection_limit: int = 15
    # A pooled connection idle this long is checked before it is used again, and replaced
    # if it no longer works; one used more recently is taken to work (app/db.py). 0
    # checks before every use, a round trip to the database each time.
    database_ping_after_idle_seconds: float = 30.0
    # A pooled connection is replaced once it is this old.
    database_pool_recycle_seconds: float = 30 * 60

    telegram_bot_token: str
    telegram_webhook_secret: str
    telegram_api_base: str = "https://api.telegram.org"
    # The bot's @username (without @), shown by the portal's Telegram Login Widget.
    telegram_bot_username: str = ""

    # Run the Procrastinate worker inside the web process. Tests turn this off and
    # drive the worker themselves.
    jobs_run_worker: bool = True
    # LISTEN/NOTIFY needs a session-mode connection. When it is unavailable (e.g. the
    # Supabase transaction pooler), set this to false and the worker polls instead.
    jobs_listen_notify: bool = True
    jobs_polling_interval_seconds: float = 5.0
    # How many jobs of each queue run at once (app/jobs.py): converting drafts,
    # publishing them, and everything quick (button answers, notes, alerts, edits).
    jobs_conversion_concurrency: int = 2
    jobs_publishing_concurrency: int = 3
    jobs_replies_concurrency: int = 2
    # Converted drafts shown, and result lines of auto-published drafts sent, at once.
    # They wait for the master channel's turn, so they have a queue of their own.
    jobs_results_concurrency: int = 2
    # A job still marked as running whose worker has sent no heartbeat for this long was
    # left by a killed process, and is queued again. Workers send one every 10 s.
    jobs_stalled_after_seconds: float = 30.0
    # First backoff before retrying a transient failure; doubles on each retry.
    jobs_retry_base_delay_seconds: float = 2.0

    # A Telegram update ID seen again within this window is a redelivery; after it, the
    # ID may have been reused by Telegram for a new update.
    telegram_update_dedup_window_seconds: float = 24 * 60 * 60

    # Login Widget data older than this is refused (limits replay of captured logins).
    telegram_login_max_age_seconds: float = 60 * 60
    # Portal sessions last this long (they survive browser restarts).
    portal_session_days: int = 30

    # A forwarded album arrives as one message per item. Its parts become one draft once
    # none has arrived for `album_quiet_seconds`, or `album_max_wait_seconds` after the
    # first, whichever comes first.
    album_quiet_seconds: float = 2.0
    album_max_wait_seconds: float = 10.0

    # A draft still converting this long after anything was last done to it has lost its
    # job (it failed for good, or was lost): /tick queues its conversion again.
    converting_stuck_after_seconds: float = 10 * 60
    # While more than this many of an operator's drafts are converting, a new one gets no
    # "Converting…" message in the master channel: in a burst it would only use up the
    # channel's turns. 0: no such count is kept. Either way the message is left out when
    # the channel has no turn free within a few seconds.
    converting_message_max_waiting: int = 5

    # Publishing rate limits (Telegram's guidance): per channel, one message per interval
    # and at most so many per window (an album counts once per item); and an overall
    # rate for the shared bot, which serves every operator.
    publishing_channel_interval_seconds: float = 1.0
    publishing_channel_max_per_window: int = 20
    publishing_channel_window_seconds: float = 60.0
    publishing_bot_max_per_second: int = 25
    # The same limits for what the bot sends to an operator's master channel (a draft's
    # "Converting…", post and review summary; an auto-published draft's post and result
    # line).
    # They count toward the bot's overall rate too. Telegram states the per-minute figure
    # for groups; for a channel it is a cautious guess, and it caps a master channel at
    # about 7 drafts shown for review a minute. A 429 is waited out either way.
    master_channel_interval_seconds: float = 1.0
    master_channel_max_per_window: int = 20
    master_channel_window_seconds: float = 60.0
    # A job waits this long for a channel's turn on the spot; for a longer wait it frees
    # its worker and comes back, this long before a turn booked for it (the shorter of
    # the two: it waits the rest on the spot).
    turn_wait_on_the_spot_seconds: float = 3.0
    turn_return_early_seconds: float = 2.0

    # Before a delivery the bot's rights in the destination channel are checked (one Bot
    # API call, and a write to the database). A channel found fine this recently is not
    # asked about again; a post it then refuses still marks it. 0 checks every time.
    publishing_rights_check_reuse_seconds: float = 5 * 60

    # A delivery still being sent after this long was interrupted (its process died): no
    # send takes longer, as Bot API calls time out after 10 s. Until then, another
    # process (the old one, during a deploy) may still be making it.
    publishing_send_timeout_seconds: float = 60.0

    # Following a link in a forwarded post (shorteners): at most so many redirects
    # (meta and script refreshes included), all within the timeout.
    link_expansion_max_redirects: int = 10
    link_expansion_timeout_seconds: float = 10.0

    # Master key of the credential vault (app/vault.py): 32 random bytes, base64. Merchant
    # connection secrets are encrypted with it; without it they cannot be saved or used.
    credentials_master_key: str = ""
    # Calls to merchants' affiliate dashboards (link generator, session check).
    merchant_timeout_seconds: float = 10.0
    # Calls to a merchant's link generator for one operator are spaced by a random gap
    # in this range, so they look like a person working, not a flood.
    merchant_call_gap_min_seconds: float = 1.0
    merchant_call_gap_max_seconds: float = 2.0
    # How long an operator's affiliate link for a product is reused before it is made
    # again.
    affiliate_link_cache_seconds: float = 7 * 24 * 60 * 60

    # Shared secret the external cron sends to POST /tick (ADR-0002). Empty refuses all.
    tick_secret: str = ""
    # /tick checks an active merchant connection once it has gone this long without
    # proof that it works (saved, checked, or a link made). The cron calls /tick every
    # hour, so an idle session is used often enough to stay alive and an expiry is found
    # soon; the 15-minute margin keeps a tick that comes a little early from skipping a
    # check until the next one.
    connection_check_due_after_seconds: float = 60 * 60 - 15 * 60
    # A session check the merchant didn't answer (it was down, or answered with an error)
    # proves nothing, so the connection stays due. It is asked again only after this
    # long: without the pause every tick, a minute apart, would call the merchant again
    # for as long as it has trouble.
    connection_check_retry_after_seconds: float = 10 * 60

    # GET /health reuses what it last read about the operators' connections and master
    # channels for this long. The host calls it every few seconds to see whether the
    # process is up, and reading every operator's rows that often is egress and load for
    # a report people look at now and then. Whether the database is reachable is asked
    # at every call all the same.
    health_report_reuse_seconds: float = 30
    # The system owner's Telegram user ID: the bot tells them about access requests from
    # the portal's login page. Unset, requests are only kept (`python -m app.cli
    # access-requests` lists them). The owner must have started a chat with the bot.
    owner_telegram_id: int | None = None
    # New access requests accepted per hour, across everyone: the login page is public,
    # so this caps the messages a flood of made-up IDs could send the owner.
    access_requests_max_per_hour: int = 20

    # The system's Telegram application (https://my.telegram.org → API development tools),
    # which listener connections log in through (ADR-0005). Unset, operators can't connect
    # a listener account.
    telegram_api_id: int | None = None
    telegram_api_hash: str = ""
    # Connecting a listener account takes steps (phone, code, maybe a 2FA password); a
    # login left unfinished this long has to start again.
    listener_login_seconds: float = 10 * 60
    # Calls to Telegram as a listener account (connecting, and each request after: reading
    # its chats takes up to twice this, a channel's missed posts four times).
    listener_timeout_seconds: float = 15.0
    # A listening client is checked this often: one that no longer gets answers from
    # Telegram (while its connection looks up) is replaced by a fresh one.
    listener_check_seconds: float = 60.0
    # Run the listener (operators' connected accounts, listening) in this process.
    listener_run: bool = True
    # A listener account's forwards to the bot go one at a time, this far apart.
    listener_forward_gap_seconds: float = 1.0
    # A wait Telegram asks of a listener account (FloodWait) up to this long is waited
    # out on the spot; a longer one makes its forwards wait, and they follow after it.
    listener_flood_wait_max_seconds: float = 5 * 60
    # A forward reaching the bot is matched to the listener's pickup of the post if its
    # latest forward attempt started at most this long ago; pickups are kept this long.
    listener_pickup_match_seconds: float = 10 * 60
    listener_pickup_keep_seconds: float = 24 * 60 * 60
    # Whether posts of protected channels ("Restrict saving content") may be sent to the
    # bot as copies, for the channels whose operator switched that on (ADR-0013). Off:
    # the switch is not offered and nothing is copied; each channel's choice is kept.
    listener_copy_protected: bool = True
    # A copy (reading the post, downloading its files, sending them again) gets this long
    # for each attempt.
    listener_copy_timeout_seconds: float = 5 * 60
    # The auto-publish limit counts drafts over this rolling window (an hour).
    auto_publish_limit_window_seconds: float = 60 * 60
    # Posts are remembered, for spotting Duplicates (ADR-0008), for the longest duplicate
    # window an operator can set (a week).
    duplicate_memory_keep_seconds: float = 7 * 24 * 60 * 60
    # The listener reconnects after this long at first, doubling up to 5 minutes.
    listener_reconnect_min_seconds: float = 1.0

    log_level: str = "INFO"

    @field_validator("owner_telegram_id", "telegram_api_id", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        """`NAME=` in .env (as .env.example has them) means not set, not a bad number."""
        return None if value == "" else value

    @model_validator(mode="after")
    def _connections_fit(self) -> Self:
        listening = JOB_QUEUE_COUNT if self.jobs_listen_notify else 0
        needed = (
            self.database_pool_size + self.database_max_overflow + self.jobs_pool_size + listening
        )
        if self.turn_return_early_seconds >= self.turn_wait_on_the_spot_seconds:
            raise ValueError(
                f"TURN_RETURN_EARLY_SECONDS ({self.turn_return_early_seconds}) must be "
                f"less than TURN_WAIT_ON_THE_SPOT_SECONDS "
                f"({self.turn_wait_on_the_spot_seconds}): a job back for its turn waits "
                "the rest on the spot."
            )
        if needed > self.database_connection_limit:
            raise ValueError(
                f"The service may open {needed} database connections "
                f"(DATABASE_POOL_SIZE {self.database_pool_size} + DATABASE_MAX_OVERFLOW "
                f"{self.database_max_overflow} + JOBS_POOL_SIZE {self.jobs_pool_size} + "
                f"{listening} for LISTEN), more than DATABASE_CONNECTION_LIMIT "
                f"({self.database_connection_limit}). Lower them, or raise the pooler's "
                "pool size and the limit with it."
            )
        return self

    @property
    def libpq_url(self) -> str:
        """URL for libpq/psycopg (Procrastinate)."""
        return libpq_url(self.database_url)

    @property
    def sqlalchemy_url(self) -> str:
        return sqlalchemy_url(self.database_url)


def libpq_url(database_url: str) -> str:
    scheme, rest = database_url.split("://", 1)
    if scheme.startswith("postgres"):
        return "postgresql://" + rest
    raise ValueError(f"Unsupported database URL scheme: {scheme}")


def sqlalchemy_url(database_url: str) -> str:
    return "postgresql+psycopg://" + libpq_url(database_url).split("://", 1)[1]
