import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

# Importing a module with jobs registers them; the job queue below runs them all.
from app import access_requests, albums, expiry, publishing, review  # noqa: F401
from app.config import Settings
from app.db import create_engine, create_sessionmaker
from app.health import router as health_router
from app.jobs import Jobs
from app.links.conversion import MerchantPacer
from app.links.expander import LinkExpander
from app.links.merchants import merchant_http_client
from app.listener import catch_up, pickups  # noqa: F401
from app.listener import expiry as listener_expiry  # noqa: F401
from app.listener.mtproto import Mtproto
from app.listener.runtime import Listener
from app.listener.telethon_mtproto import TelethonMtproto
from app.portal.api import router as portal_router
from app.portal.channels import router as channels_router
from app.portal.connections import router as connections_router
from app.portal.listener import router as listener_router
from app.portal.master_channel import router as master_channel_router
from app.portal.publishing_settings import router as publishing_settings_router
from app.telegram.client import TelegramClient
from app.telegram.rate_limit import Limits, SendRateLimiter
from app.telegram.webhook import router as telegram_router
from app.tick import router as tick_router
from app.vault import Vault

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, *, mtproto: Mtproto | None = None) -> FastAPI:
    """`mtproto`: how the system acts as operators' Telegram accounts (tests pass a fake)."""
    settings = settings or Settings()
    # Built first: a malformed master key stops the service at start.
    vault = Vault(settings.credentials_master_key)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        sessionmaker = create_sessionmaker(engine)
        http = httpx.AsyncClient(timeout=httpx.Timeout(10.0))
        telegram = TelegramClient(
            http, api_base=settings.telegram_api_base, token=settings.telegram_bot_token
        )
        rate_limiter = SendRateLimiter(Limits.from_settings(settings))
        # Links in forwarded posts lead anywhere: their own client, apart from Telegram's.
        web_http = httpx.AsyncClient()
        link_expander = LinkExpander(
            web_http,
            max_redirects=settings.link_expansion_max_redirects,
            timeout_seconds=settings.link_expansion_timeout_seconds,
        )
        # Calls to merchants with an operator's credentials: a client of their own.
        merchant_http = merchant_http_client(settings.merchant_timeout_seconds)
        dependencies = {
            "sessionmaker": sessionmaker,
            "telegram": telegram,
            "settings": settings,
            "rate_limiter": rate_limiter,
            "master_rate_limiter": rate_limiter.sharing_the_bot_rate(
                Limits.of_master_channels(settings)
            ),
            "link_expander": link_expander,
            "vault": vault,
            "merchant_http": merchant_http,
            # Spaces calls to merchants across every job of this process.
            "merchant_pacer": MerchantPacer(
                settings.merchant_call_gap_min_seconds, settings.merchant_call_gap_max_seconds
            ),
        }
        jobs = Jobs(settings, dependencies)
        # Jobs that queue further jobs reach the queue through their context too.
        dependencies["jobs"] = jobs
        listener = Listener(settings, sessionmaker, vault, app.state.mtproto, jobs)
        dependencies["listener"] = listener
        await jobs.open()
        app.state.engine = engine
        app.state.sessionmaker = sessionmaker
        app.state.jobs = jobs
        app.state.telegram = telegram
        app.state.merchant_http = merchant_http
        try:
            await jobs.requeue_stalled()
            await publishing.resume_interrupted(sessionmaker, jobs)
        except Exception:
            # The database may be unreachable at start; the service still starts.
            logger.exception("could not check for interrupted publishing")
        if settings.jobs_run_worker:
            jobs.start_worker()
        app.state.listener = listener
        try:
            await listener.start()
        except Exception:
            # The database may be unreachable at start; the service still starts.
            logger.exception("could not start the listener")
        try:
            yield
        finally:
            await listener.close()
            await jobs.close()
            await http.aclose()
            await web_http.aclose()
            await merchant_http.aclose()
            await engine.dispose()

    app = FastAPI(title="Affiliate Post Automation", lifespan=lifespan)
    app.state.settings = settings
    app.state.vault = vault
    app.state.mtproto = mtproto or TelethonMtproto(
        settings.telegram_api_id,
        settings.telegram_api_hash,
        timeout_seconds=settings.listener_timeout_seconds,
        copy_timeout_seconds=settings.listener_copy_timeout_seconds,
    )
    app.include_router(health_router)
    app.include_router(telegram_router)
    app.include_router(portal_router)
    app.include_router(channels_router)
    app.include_router(connections_router)
    app.include_router(listener_router)
    app.include_router(master_channel_router)
    app.include_router(publishing_settings_router)
    app.include_router(tick_router)
    return app
