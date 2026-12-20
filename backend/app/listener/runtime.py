"""The listener at run time: one connected client per active listener connection, inside
the web process (ADR-0005), each supervised and restarted with backoff if it fails.

Telegram allows one live client per session (a second one risks AuthKeyDuplicated), so
everything done as an operator's account while their listener runs goes through its live
client: `client(user_id)` lends it (waiting a while if it is reconnecting), or connects
briefly when the operator has no listener running. A borrower whose client is stopped
under it (the operator disconnects) gets an error.

The listened chats are kept in memory per operator and refreshed when the operator changes
them, without reconnecting. Only one process may run the listener, and the jobs that use
it run in that process too: on one Render web service, they do.
"""

import asyncio
import contextlib
import functools
import logging
import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import publishing_settings
from app.config import Settings
from app.jobs import Jobs
from app.links.merchants import enabled_adapters
from app.listener import catch_up, connection, pickups, protected
from app.listener.connection import ActiveSession
from app.listener.mtproto import (
    ChannelPost,
    Client,
    LoginRefused,
    Mtproto,
    Refusal,
    TelegramUnreachable,
)
from app.log import log_context
from app.models import ListenedChannel
from app.vault import Vault

logger = logging.getLogger(__name__)

_MAX_BACKOFF_SECONDS = 300.0


class Listener:
    def __init__(
        self,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        vault: Vault,
        mtproto: Mtproto,
        jobs: Jobs,
    ) -> None:
        self._settings = settings
        self._sessionmaker = sessionmaker
        self._vault = vault
        self._mtproto = mtproto
        self._jobs = jobs
        bot_id = int(settings.telegram_bot_token.split(":", 1)[0])
        self._forwarding = pickups.ForwardingSettings(
            forward_to=settings.telegram_bot_username or bot_id,
            bot_id=bot_id,
            adapters=enabled_adapters(),
            flood_wait_max_seconds=settings.listener_flood_wait_max_seconds,
            copy_protected=settings.listener_copy_protected,
        )
        self._line = pickups.ForwardLine(gap_seconds=settings.listener_forward_gap_seconds)
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        # Each operator's line of forwards being worked apart from the posts being heard.
        self._line_tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._live: dict[uuid.UUID, tuple[Client, ActiveSession]] = {}
        # Set while the operator's listener is connected (`_live` holds its client).
        self._connected: dict[uuid.UUID, asyncio.Event] = {}
        self._chats: dict[uuid.UUID, frozenset[int]] = {}
        # Serialises reading the listened chats, so an older read never lands last.
        self._chats_lock: dict[uuid.UUID, asyncio.Lock] = {}

    async def start(self) -> None:
        """Start listening for every active listener connection."""
        if not self._settings.listener_run:
            return
        async with self._sessionmaker() as db:
            users = await connection.active_operators(db)
        for user_id in users:
            self._start(user_id)
        logger.info("listener started for %d connections", len(users))

    async def close(self) -> None:
        for user_id in list(self._tasks):
            await self.stop(user_id)

    async def reload(self, user_id: uuid.UUID) -> None:
        """The operator's connection changed (connected, reconnected): listen afresh."""
        await self.stop(user_id)
        if self._settings.listener_run:
            self._start(user_id)

    async def stop(self, user_id: uuid.UUID) -> None:
        task = self._tasks.pop(user_id, None)
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def refresh_channels(self, user_id: uuid.UUID) -> None:
        """The operator switched listening on or off somewhere."""
        if user_id in self._tasks:
            await self._load_chats(user_id)

    async def delete_forward(self, user_id: uuid.UUID, message_ids: Sequence[int]) -> None:
        """Delete forwards from the listener's own side of its chat with the bot."""
        async with self.client(user_id) as client:
            await client.delete_own(self._forwarding.forward_to, message_ids)

    @property
    def copy_available(self) -> bool:
        """Whether protected channels' posts may be copied at all (ADR-0013): the system
        owner's setting."""
        return self._forwarding.copy_protected

    def record_protected(self, channel: ListenedChannel, is_protected: bool) -> bool:
        """A listened channel is protected, or not, as Telegram says now (the caller
        commits, then calls `alert_protected` if this returns true): see
        `protected.record`."""
        return protected.record(channel, is_protected, copy_available=self.copy_available)

    async def alert_protected(self, user_id: uuid.UUID, channel_id: uuid.UUID) -> None:
        await protected.alert(self._jobs, user_id, channel_id)

    def listening(self, user_id: uuid.UUID) -> bool:
        """The operator's listener is connected to Telegram right now (not reconnecting,
        and not stopped)."""
        return user_id in self._live

    @contextlib.asynccontextmanager
    async def client(self, user_id: uuid.UUID) -> AsyncIterator[Client]:
        """The operator's connected client: their live listener's, or a brief connection.
        Raises ListenerUnavailable, TelegramUnreachable (the listener stays disconnected);
        a session Telegram ended marks the connection expired and raises LoginRefused
        (SESSION_ENDED)."""
        supervisor = self._tasks.get(user_id)
        if supervisor is not None:
            # Never a second client beside a running listener: wait for it to reconnect,
            # or to stop (its connection gone or expired).
            connected = asyncio.ensure_future(
                self._connected.setdefault(user_id, asyncio.Event()).wait()
            )
            done, _ = await asyncio.wait(
                {connected, supervisor},
                timeout=self._settings.listener_timeout_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            connected.cancel()
            if not done:
                raise TelegramUnreachable("the listener is reconnecting")
        live = self._live.get(user_id)
        if live is None:
            async with self._sessionmaker() as db:
                active = await connection.active_session(db, self._vault, user_id)
        else:
            active = live[1]
        try:
            if live is not None:
                yield live[0]
            else:
                async with self._mtproto.connect(active.session) as brief:
                    yield brief
        except LoginRefused as refused:
            if refused.refusal is Refusal.SESSION_ENDED:
                await self._session_ended(user_id, active, refused.reason)
            raise

    def _start(self, user_id: uuid.UUID) -> None:
        self._tasks[user_id] = asyncio.create_task(
            self._supervise(user_id), name=f"listener-{user_id}"
        )

    async def _load_chats(self, user_id: uuid.UUID) -> None:
        async with self._chats_lock.setdefault(user_id, asyncio.Lock()):
            async with self._sessionmaker() as db:
                self._chats[user_id] = frozenset(
                    await db.scalars(
                        select(ListenedChannel.chat_id).where(
                            ListenedChannel.user_id == user_id, ListenedChannel.listening
                        )
                    )
                )

    async def _supervise(self, user_id: uuid.UUID) -> None:
        with log_context(operator_id=user_id):
            try:
                await self._keep_listening(user_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("listener stopped by an unexpected error")
            finally:
                self._live.pop(user_id, None)
                self._connected.pop(user_id, None)
                self._chats.pop(user_id, None)
                if self._tasks.get(user_id) is asyncio.current_task():
                    del self._tasks[user_id]

    async def _keep_listening(self, user_id: uuid.UUID) -> None:
        """Keep the operator's client listening until their connection is gone or expired,
        reconnecting with backoff after errors and dropped connections."""
        delay = self._settings.listener_reconnect_min_seconds
        connected = self._connected.setdefault(user_id, asyncio.Event())
        while True:
            active: ActiveSession | None = None
            try:
                async with self._sessionmaker() as db:
                    active = await connection.active_session(db, self._vault, user_id)
                await self._load_chats(user_id)
                async with self._mtproto.connect(active.session) as client:
                    self._live[user_id] = (client, active)
                    connected.set()
                    delay = self._settings.listener_reconnect_min_seconds
                    logger.info("listener connected to Telegram")
                    await self._listen(user_id, client)
                logger.warning("listener disconnected; reconnecting")
            except connection.ListenerUnavailable:
                logger.info("listener stopped: no active connection")
                return
            except LoginRefused as refused:
                if refused.refusal is Refusal.SESSION_ENDED and active is not None:
                    try:
                        await self._session_ended(user_id, active, refused.reason)
                    except Exception:
                        # Not recorded (the database?): the next attempt finds the
                        # session ended again and records it then.
                        logger.exception("ended listener session not recorded; retrying")
                    else:
                        return
                else:
                    logger.warning("listener failed: %s; reconnecting", refused.reason)
            except TelegramUnreachable as unreachable:
                logger.warning("listener lost Telegram: %s; reconnecting", unreachable)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("listener failed; reconnecting")
            finally:
                connected.clear()
                self._live.pop(user_id, None)
            await asyncio.sleep(delay)
            delay = min(delay * 2, _MAX_BACKOFF_SECONDS)

    async def _listen(self, user_id: uuid.UUID, client: Client) -> None:
        """Listen until the connection ends, checking now and then that Telegram still
        answers. A client can stay connected and hear nothing (after the host's clock
        jumped, Telethon drops everything Telegram sends): the check then raises
        TelegramUnreachable, and the supervisor connects a fresh client."""
        listening = asyncio.create_task(
            client.listen(
                functools.partial(self._on_post, user_id, client),
                functools.partial(self._catch_up, user_id, client),
            )
        )
        try:
            while True:
                done, _ = await asyncio.wait(
                    {listening}, timeout=self._settings.listener_check_seconds
                )
                if done:
                    break
                await client.check()
                await self._log_waiting(user_id)
                self._work_line_apart(user_id, client)
        finally:
            line_task = self._line_tasks.pop(user_id, None)
            if line_task is not None and line_task is not asyncio.current_task():
                line_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await line_task
            if not listening.done():
                listening.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await listening
        await listening

    async def _catch_up(self, user_id: uuid.UUID, client: Client) -> None:
        async with self._sessionmaker() as db:
            window = (await publishing_settings.view(db, user_id)).catch_up_minutes
        await catch_up.catch_up(
            self._sessionmaker,
            self._jobs,
            client,
            user_id,
            self._forwarding,
            self._line,
            window=timedelta(minutes=window),
        )
        # Posts left in line by an earlier connection, in channels with nothing new.
        self._work_line_apart(user_id, client)

    def _work_line_apart(self, user_id: uuid.UUID, client: Client) -> None:
        """Have the operator's line of forwards worked (posts Telegram made the account
        wait for), without waiting for it: a long line must not hold up the listener's
        checks. Nothing when it is being worked this way already."""
        running = self._line_tasks.get(user_id)
        if running is None or running.done():
            self._line_tasks[user_id] = asyncio.create_task(
                self._work_line(user_id, client), name=f"listener-line-{user_id}"
            )

    async def _work_line(self, user_id: uuid.UUID, client: Client) -> None:
        with log_context(operator_id=user_id):
            try:
                await self._line.work(
                    self._sessionmaker, self._jobs, client, user_id, self._forwarding
                )
            except LoginRefused as refused:
                live = self._live.get(user_id)
                if refused.refusal is Refusal.SESSION_ENDED and live is not None:
                    await self._session_ended(user_id, live[1], refused.reason)
                else:
                    logger.warning("listener's waiting forwards not made: %s", refused.reason)
            except TelegramUnreachable as unreachable:
                logger.warning("listener's waiting forwards not made: %s", unreachable)
            except Exception:
                logger.exception("listener's waiting forwards not made")

    async def _log_waiting(self, user_id: uuid.UUID) -> None:
        """Say how many of the operator's posts wait to be forwarded, while any does."""
        try:
            count, oldest_seconds = await self._line.waiting(self._sessionmaker, user_id)
        except Exception:
            logger.exception("listener's waiting forwards not counted")
            return
        if count:
            with log_context(
                operator_id=user_id, waiting=count, oldest_seconds=round(oldest_seconds)
            ):
                logger.info("listened posts waiting to be forwarded")

    async def _on_post(self, user_id: uuid.UUID, client: Client, post: ChannelPost) -> None:
        if post.chat_id not in self._chats.get(user_id, frozenset()):
            return
        try:
            await pickups.handle_post(
                self._sessionmaker, self._jobs, client, user_id, post, self._forwarding, self._line
            )
        except LoginRefused as refused:
            live = self._live.get(user_id)
            if refused.refusal is Refusal.SESSION_ENDED and live is not None:
                await self._session_ended(user_id, live[1], refused.reason)
            else:
                with log_context(operator_id=user_id, chat_id=post.chat_id):
                    logger.exception("listened post not handled")
        except Exception:
            # One post's failure must not stop listening.
            with log_context(operator_id=user_id, chat_id=post.chat_id):
                logger.exception("listened post not handled")

    async def _session_ended(self, user_id: uuid.UUID, active: ActiveSession, reason: str) -> None:
        """Telegram ended the session, however it was found: the connection expires (one
        alert) and its listener stops."""
        async with self._sessionmaker() as db:
            await connection.record_expired(db, self._jobs, user_id, active.connected_at, reason)
        supervisor = self._tasks.get(user_id)
        # Halted here unless this is the supervisor itself (it returns on its own).
        if supervisor is not None and supervisor is not asyncio.current_task():
            del self._tasks[user_id]
            supervisor.cancel()
