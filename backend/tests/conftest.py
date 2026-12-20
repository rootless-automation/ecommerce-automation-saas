import io
import json
import logging
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any

import httpx
import psycopg
import pytest
import respx
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import text

from app.config import Settings, libpq_url, sqlalchemy_url
from app.identity import allowlist_telegram_user, remove_from_allowlist
from app.log import configure_logging
from app.main import create_app
from tests.fake_affise import FakeAffise
from tests.fake_daraz import FakeDaraz
from tests.fake_mtproto import FakeMtproto
from tests.fake_telegram import FakeTelegram
from tests.fake_web import FakeWeb
from tests.telegram_login import signed_login

ADMIN_DATABASE_URL = os.environ.get(
    "TEST_ADMIN_DATABASE_URL", "postgresql://app:app@localhost:54329/app"
)
TEST_DATABASE_NAME = "app_test"
TEST_DATABASE_URL = ADMIN_DATABASE_URL.rsplit("/", 1)[0] + f"/{TEST_DATABASE_NAME}"

BOT_TOKEN = "123456:TEST-TOKEN"
WEBHOOK_SECRET = "test-webhook-secret"
TICK_SECRET = "test-tick-secret"
TELEGRAM_API = "https://telegram.test"
# A random AES-256 key (base64), as CREDENTIALS_MASTER_KEY holds in production.
CREDENTIALS_MASTER_KEY = "q7Jx0Hf0k8yQd6S2b3s5ZtV1nL9wR4eP+uC2mA8oKXg="
OPERATOR_TELEGRAM_ID = 111_111
STRANGER_TELEGRAM_ID = 999_999
OTHER_OPERATOR_TELEGRAM_ID = 222_222


@pytest.fixture(scope="session")
def migrated_database() -> str:
    try:
        admin = psycopg.connect(libpq_url(ADMIN_DATABASE_URL), autocommit=True)
    except psycopg.OperationalError as exc:  # pragma: no cover - environment problem
        pytest.exit(f"Test Postgres is not reachable ({exc}). Run `docker compose up -d`.")
    with admin:
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DATABASE_NAME} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {TEST_DATABASE_NAME}")
    alembic_config = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    alembic_config.set_main_option("sqlalchemy.url", sqlalchemy_url(TEST_DATABASE_URL))
    command.upgrade(alembic_config, "head")
    return TEST_DATABASE_URL


@pytest.fixture
def database_url(migrated_database: str) -> str:
    with psycopg.connect(libpq_url(migrated_database), autocommit=True) as conn:
        tables = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
            "AND tablename <> 'alembic_version'"
        ).fetchall()
        conn.execute("TRUNCATE " + ", ".join(t[0] for t in tables) + " RESTART IDENTITY CASCADE")
    return migrated_database


@pytest.fixture
def settings(database_url: str, request: pytest.FixtureRequest) -> Settings:
    """`@pytest.mark.settings(**overrides)` changes them for one test."""
    marker = request.node.get_closest_marker("settings")
    defaults = Settings(
        database_url=database_url,
        telegram_bot_token=BOT_TOKEN,
        telegram_webhook_secret=WEBHOOK_SECRET,
        telegram_api_base=TELEGRAM_API,
        tick_secret=TICK_SECRET,
        credentials_master_key=CREDENTIALS_MASTER_KEY,
        # No owner unless a test names one (never the developer's own, from .env).
        owner_telegram_id=None,
        # Flush an album as soon as the job runs; tests send every part before that.
        album_quiet_seconds=0,
        listener_reconnect_min_seconds=0.01,
        jobs_run_worker=False,
        # Retry transient failures immediately so tests don't wait on backoff.
        jobs_retry_base_delay_seconds=0,
        # /health reads the operators' connections at every call, unless a test is about
        # reusing what it read.
        health_report_reuse_seconds=0,
        # A session check that got no answer is asked again at the next tick, unless a
        # test is about the pause.
        connection_check_retry_after_seconds=0,
        # Call Daraz without the human-like pauses, unless a test is about them.
        merchant_call_gap_min_seconds=0,
        merchant_call_gap_max_seconds=0,
        # No pause between two messages to a master channel, unless a test is about it.
        master_channel_interval_seconds=0,
        # A listener forwards without pausing between posts, unless a test is about it.
        listener_forward_gap_seconds=0,
        # The bot's rights in a channel are checked before every delivery, unless a test
        # is about reusing a check.
        publishing_rights_check_reuse_seconds=0,
        # Every draft says "Converting…", however many wait, unless a test is about that.
        converting_message_max_waiting=0,
    )
    return defaults.model_copy(update=marker.kwargs if marker else {})


@pytest.fixture
def outbound_http() -> Iterator[respx.MockRouter]:
    """Every request the app makes goes to a fake (never to the real internet)."""
    with respx.mock(assert_all_called=False) as router:
        yield router


@pytest.fixture
def fake_telegram(outbound_http: respx.MockRouter) -> FakeTelegram:
    fake = FakeTelegram(api_base=TELEGRAM_API, token=BOT_TOKEN)
    fake.install(outbound_http)
    return fake


@pytest.fixture
def fake_daraz(outbound_http: respx.MockRouter, fake_telegram: FakeTelegram) -> FakeDaraz:
    fake = FakeDaraz()
    fake.install(outbound_http)
    return fake


@pytest.fixture
def fake_affise(outbound_http: respx.MockRouter, fake_telegram: FakeTelegram) -> FakeAffise:
    """Affise, which hosts Cartup's affiliate program."""
    fake = FakeAffise()
    fake.install(outbound_http)
    return fake


@pytest.fixture
def fake_web(
    outbound_http: respx.MockRouter, fake_daraz: FakeDaraz, fake_affise: FakeAffise
) -> FakeWeb:
    """The open web, behind the Telegram, Daraz and Affise fakes (whose routes must match
    first)."""
    fake = FakeWeb()
    fake.install(outbound_http)
    return fake


@pytest.fixture
def fake_mtproto() -> FakeMtproto:
    """Operators' Telegram accounts, as the listener reaches them."""
    return FakeMtproto()


@pytest.fixture
async def app(
    settings: Settings, fake_telegram: FakeTelegram, fake_web: FakeWeb, fake_mtproto: FakeMtproto
) -> AsyncIterator[FastAPI]:
    application = create_app(settings, mtproto=fake_mtproto)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    # https, as in production, so the Secure session cookie is sent back.
    async with httpx.AsyncClient(transport=transport, base_url="https://app.test") as c:
        yield c


Webhook = Callable[..., Awaitable[httpx.Response]]


@pytest.fixture
def send_update(client: httpx.AsyncClient) -> Webhook:
    async def _send(
        update: dict[str, Any], *, secret: str | None = WEBHOOK_SECRET
    ) -> httpx.Response:
        headers = {} if secret is None else {"X-Telegram-Bot-Api-Secret-Token": secret}
        return await client.post("/telegram/webhook", json=update, headers=headers)

    return _send


RunJobs = Callable[[], Awaitable[None]]


@pytest.fixture
def run_jobs(app: FastAPI) -> RunJobs:
    async def _run() -> None:
        await app.state.jobs.run_until_idle()

    return _run


@pytest.fixture
def run_workers(app: FastAPI) -> RunJobs:
    """Run the jobs as production does: each queue with its own worker, several jobs at
    once. `run_jobs` runs them one at a time, which keeps a test's calls in order."""

    async def _run() -> None:
        await app.state.jobs.run_workers_until_idle()

    return _run


Allowlist = Callable[[int], Awaitable[None]]


@pytest.fixture
def allowlist(app: FastAPI) -> Allowlist:
    """Put a Telegram user on the allowlist (what the system owner does before sign-up opens)."""

    async def _allowlist(telegram_user_id: int) -> None:
        async with app.state.sessionmaker() as session:
            await allowlist_telegram_user(session, telegram_user_id)

    return _allowlist


@pytest.fixture
def remove_allowlisted(app: FastAPI) -> Allowlist:
    """Take a Telegram user off the allowlist."""

    async def _remove(telegram_user_id: int) -> None:
        async with app.state.sessionmaker() as session:
            await remove_from_allowlist(session, telegram_user_id)

    return _remove


PortalLogin = Callable[..., Awaitable[httpx.Response]]


@pytest.fixture
def portal_login(client: httpx.AsyncClient) -> PortalLogin:
    """Log in to the portal with Telegram Login Widget data signed by Telegram."""

    async def _login(telegram_user_id: int, **fields: Any) -> httpx.Response:
        return await client.post(
            "/api/auth/telegram",
            json=signed_login(telegram_user_id, bot_token=BOT_TOKEN, **fields),
        )

    return _login


async def become_operator(app: FastAPI, telegram_user_id: int = OPERATOR_TELEGRAM_ID) -> None:
    """How a real operator starts: the owner allowlists them, they log in to the portal,
    and they set their master channel."""
    async with app.state.sessionmaker() as session:
        await allowlist_telegram_user(session, telegram_user_id)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://app.test") as portal:
        response = await portal.post(
            "/api/auth/telegram", json=signed_login(telegram_user_id, bot_token=BOT_TOKEN)
        )
        response.raise_for_status()
    await give_master_channel(app, telegram_user_id)


@pytest.fixture
async def operator(app: FastAPI) -> int:
    """An operator who has logged in to the portal once and has a master channel. Returns
    their Telegram ID."""
    await become_operator(app)
    return OPERATOR_TELEGRAM_ID


@dataclass
class Portal:
    """One operator's logged-in browser."""

    http: httpx.AsyncClient
    csrf_token: str
    telegram_user_id: int

    async def register(self, channel: str) -> httpx.Response:
        return await self.http.post(
            "/api/channels", json={"channel": channel}, headers={"X-CSRF-Token": self.csrf_token}
        )

    async def channels(self) -> list[dict[str, Any]]:
        response = await self.http.get("/api/channels")
        response.raise_for_status()
        channels: list[dict[str, Any]] = response.json()
        return channels

    async def reverify(self, channel_id: str) -> httpx.Response:
        return await self.http.post(
            f"/api/channels/{channel_id}/verify", headers={"X-CSRF-Token": self.csrf_token}
        )

    async def remove(self, channel_id: str) -> httpx.Response:
        return await self.http.delete(
            f"/api/channels/{channel_id}", headers={"X-CSRF-Token": self.csrf_token}
        )

    async def master_channel(self) -> dict[str, Any] | None:
        response = await self.http.get("/api/master-channel")
        response.raise_for_status()
        found: dict[str, Any] | None = response.json()["master_channel"]
        return found

    async def set_master_channel(self, channel: str) -> httpx.Response:
        return await self.http.put(
            "/api/master-channel",
            json={"channel": channel},
            headers={"X-CSRF-Token": self.csrf_token},
        )

    async def reverify_master_channel(self) -> httpx.Response:
        return await self.http.post(
            "/api/master-channel/verify", headers={"X-CSRF-Token": self.csrf_token}
        )

    async def remove_master_channel(self) -> httpx.Response:
        return await self.http.delete(
            "/api/master-channel", headers={"X-CSRF-Token": self.csrf_token}
        )

    async def connection(self, merchant: str) -> httpx.Response:
        return await self.http.get(f"/api/connections/{merchant}")

    async def connect(self, merchant: str, pasted: str) -> httpx.Response:
        return await self.http.put(
            f"/api/connections/{merchant}",
            json={"credentials": pasted},
            headers={"X-CSRF-Token": self.csrf_token},
        )

    async def test_connection(self, merchant: str) -> httpx.Response:
        return await self.http.post(
            f"/api/connections/{merchant}/test", headers={"X-CSRF-Token": self.csrf_token}
        )

    async def disconnect(self, merchant: str) -> httpx.Response:
        return await self.http.delete(
            f"/api/connections/{merchant}", headers={"X-CSRF-Token": self.csrf_token}
        )

    async def daraz_connection(self) -> httpx.Response:
        return await self.http.get("/api/connections/daraz")

    async def connect_daraz(self, pasted: str) -> httpx.Response:
        return await self.http.put(
            "/api/connections/daraz",
            json={"cookies": pasted},
            headers={"X-CSRF-Token": self.csrf_token},
        )

    async def test_daraz(self) -> httpx.Response:
        return await self.http.post(
            "/api/connections/daraz/test", headers={"X-CSRF-Token": self.csrf_token}
        )

    async def disconnect_daraz(self) -> httpx.Response:
        return await self.http.delete(
            "/api/connections/daraz", headers={"X-CSRF-Token": self.csrf_token}
        )

    async def listener(self) -> dict[str, Any]:
        response = await self.http.get("/api/listener")
        response.raise_for_status()
        listener: dict[str, Any] = response.json()
        return listener

    async def listener_step(self, step: str, **body: str) -> httpx.Response:
        """A listener login step: `login` (phone), `login/code` or `login/password`."""
        return await self.http.post(
            f"/api/listener/{step}", json=body, headers={"X-CSRF-Token": self.csrf_token}
        )

    async def cancel_listener_login(self) -> httpx.Response:
        return await self.http.delete(
            "/api/listener/login", headers={"X-CSRF-Token": self.csrf_token}
        )

    async def listened_channels(self) -> httpx.Response:
        return await self.http.get("/api/listener/channels")

    async def set_listened_channel(self, chat_id: int, **changes: Any) -> httpx.Response:
        """Switch listening on or off (`listening`), set the `approval_mode`, or switch
        Copy protected posts on or off (`copy_protected`)."""
        return await self.http.put(
            f"/api/listener/channels/{chat_id}",
            json=changes,
            headers={"X-CSRF-Token": self.csrf_token},
        )

    async def disconnect_listener(self) -> httpx.Response:
        return await self.http.delete("/api/listener", headers={"X-CSRF-Token": self.csrf_token})


LogIn = Callable[[int], Awaitable[Portal]]


def master_channel_of(telegram_user_id: int) -> int:
    """The chat ID of the master channel `log_in` gives an operator."""
    return -1001900000000 - telegram_user_id


async def give_master_channel(app: FastAPI, telegram_user_id: int) -> None:
    """Give a logged-in operator a working master channel (`master_channel_of`), as if
    they had registered it in the portal: where their drafts are posted and reviewed."""
    async with app.state.sessionmaker() as db:
        await db.execute(
            text(
                "INSERT INTO master_channels "
                "(id, user_id, chat_id, title, status, last_checked_at) "
                "SELECT gen_random_uuid(), user_id, :chat_id, 'Deals Staging', 'ok', now() "
                "FROM login_identities WHERE provider_user_id = :telegram_id"
            ),
            {"chat_id": master_channel_of(telegram_user_id), "telegram_id": str(telegram_user_id)},
        )
        await db.commit()


@pytest.fixture
async def log_in(app: FastAPI, request: pytest.FixtureRequest) -> AsyncIterator[LogIn]:
    """Allowlist a Telegram user and log them in to the portal in their own browser.
    Log each user in once per test: a second login in the same second is a replay.

    The operator gets a working master channel (`master_channel_of`), as every operator
    who reviews drafts has, unless the test is marked `without_master_channel`."""
    with_master_channel = request.node.get_closest_marker("without_master_channel") is None
    async with AsyncExitStack() as stack:

        async def _log_in(telegram_user_id: int) -> Portal:
            async with app.state.sessionmaker() as db:
                await allowlist_telegram_user(db, telegram_user_id)
            http = await stack.enter_async_context(
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="https://app.test"
                )
            )
            login = await http.post(
                "/api/auth/telegram",
                json=signed_login(
                    telegram_user_id, bot_token=BOT_TOKEN, auth_date=int(time.time())
                ),
            )
            login.raise_for_status()
            if with_master_channel:
                await give_master_channel(app, telegram_user_id)
            return Portal(http, login.json()["csrf_token"], telegram_user_id)

        yield _log_in


LogLines = Callable[[], list[dict[str, Any]]]


@pytest.fixture
def log_lines() -> Iterator[LogLines]:
    """Configures the app's JSON logging into a buffer; call to read the lines so far."""
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)
    yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    root.handlers, root.level = saved_handlers, saved_level
