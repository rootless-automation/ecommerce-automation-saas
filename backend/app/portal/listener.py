"""Portal API for the listener connection: connect a Telegram account step by step (phone,
code, 2FA password), see its status, cancel a login, disconnect and wipe. Responses carry
the status and the account's name, never the session."""

import json
import uuid
from collections.abc import Awaitable
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from app.listener import channels, connection
from app.listener.channels import ListenedChannelView
from app.listener.connection import ListenerState, ListenerView
from app.listener.mtproto import (
    LoginRefused,
    Mtproto,
    MtprotoUnavailable,
    Refusal,
    TelegramUnreachable,
)
from app.listener.runtime import Listener
from app.portal.api import CsrfProtectedSession, CurrentSession, Db, require_json
from app.publishing_settings import ApprovalMode
from app.vault import Vault, VaultLocked

router = APIRouter(prefix="/api/listener")


async def _field(request: Request, name: str) -> str:
    """One string field of the JSON body. Read by hand: FastAPI's own validation errors
    echo the request body, which would send a password back."""
    try:
        body = json.loads(await request.body())
    except ValueError:
        body = None
    value = body.get(name) if isinstance(body, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(status_code=422, detail=f'Send {{"{name}": "…"}}.')
    return value


def _deps(request: Request) -> tuple[Vault, Mtproto]:
    return request.app.state.vault, request.app.state.mtproto


def _listener(request: Request) -> Listener:
    listener: Listener = request.app.state.listener
    return listener


async def _connected(request: Request, view: ListenerView, user_id: uuid.UUID) -> ListenerView:
    """After a login step: once connected, the account starts listening."""
    if view.state is ListenerState.ACTIVE and view.login is None:
        await _listener(request).reload(user_id)
    return view


async def _answer(step: Awaitable[ListenerView]) -> dict[str, Any]:
    return _listener_json(await _run(step))


async def _run[T](step: Awaitable[T]) -> T:
    """Run a step that may call Telegram, turning what can go wrong into answers for the
    operator."""
    try:
        return await step
    except LoginRefused as refused:
        if refused.refusal is Refusal.SESSION_ENDED:
            # A session that ended needs a new login, not a corrected input.
            detail = f"{refused.reason} {connection.RECONNECT}"
            raise HTTPException(status_code=409, detail=detail) from refused
        raise HTTPException(status_code=422, detail=refused.reason) from refused
    except connection.ListenerUnavailable as error:
        raise HTTPException(status_code=409, detail=error.reason) from error
    except channels.ChannelNotFound as error:
        raise HTTPException(status_code=404, detail=error.reason) from error
    except (
        channels.NotJoined,
        channels.IsDestination,
        channels.IsMasterChannel,
        channels.NotProtected,
        channels.CopyUnavailable,
    ) as error:
        raise HTTPException(status_code=409, detail=error.reason) from error
    except connection.PhoneRefused as refused:
        raise HTTPException(status_code=422, detail=refused.reason) from refused
    except (connection.LoginNotStarted, connection.AccountTaken) as error:
        raise HTTPException(status_code=409, detail=error.reason) from error
    except TelegramUnreachable as error:
        raise HTTPException(
            status_code=502, detail="Telegram couldn't be reached. Please try again."
        ) from error
    except MtprotoUnavailable as error:
        raise HTTPException(
            status_code=503,
            detail="The server can't connect Telegram accounts yet: its Telegram app ID "
            "and hash are not set.",
        ) from error
    except VaultLocked as error:
        raise HTTPException(
            status_code=503,
            detail="The server can't store connections yet: its encryption key is not set.",
        ) from error


@router.get("")
async def read_listener(db: Db, session: CurrentSession) -> dict[str, Any]:
    return _listener_json(await connection.view(db, session.user_id))


@router.post("/login", dependencies=[Depends(require_json)])
async def start_login(request: Request, db: Db, session: CsrfProtectedSession) -> dict[str, Any]:
    vault, mtproto = _deps(request)
    phone = await _field(request, "phone")
    lifetime = timedelta(seconds=request.app.state.settings.listener_login_seconds)
    return await _answer(
        connection.start_login(db, vault, mtproto, session.user_id, phone, lifetime=lifetime)
    )


@router.post("/login/code", dependencies=[Depends(require_json)])
async def submit_code(request: Request, db: Db, session: CsrfProtectedSession) -> dict[str, Any]:
    vault, mtproto = _deps(request)
    code = await _field(request, "code")
    view = await _run(connection.submit_code(db, vault, mtproto, session.user_id, code))
    return _listener_json(await _connected(request, view, session.user_id))


@router.post("/login/password", dependencies=[Depends(require_json)])
async def submit_password(
    request: Request, db: Db, session: CsrfProtectedSession
) -> dict[str, Any]:
    vault, mtproto = _deps(request)
    password = await _field(request, "password")
    view = await _run(connection.submit_password(db, vault, mtproto, session.user_id, password))
    return _listener_json(await _connected(request, view, session.user_id))


@router.delete("/login", status_code=204)
async def cancel_login(db: Db, session: CsrfProtectedSession) -> None:
    await connection.cancel_login(db, session.user_id)


@router.delete("", status_code=204)
async def disconnect(request: Request, db: Db, session: CsrfProtectedSession) -> None:
    vault, mtproto = _deps(request)
    # Stopped first: the session is logged out, and only one client may use it.
    await _listener(request).stop(session.user_id)
    await connection.disconnect(db, vault, mtproto, session.user_id)


@router.get("/channels")
async def list_listened_channels(
    request: Request, db: Db, session: CurrentSession
) -> dict[str, Any]:
    found = await _run(channels.list_channels(db, _listener(request), session.user_id))
    return {
        "channels": [_channel_json(view) for view in found],
        # Whether "Copy protected posts" can be switched on at all (the system owner's
        # setting).
        "copy_available": _listener(request).copy_available,
    }


class ChannelChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")

    listening: bool | None = None
    approval_mode: ApprovalMode | None = None
    copy_protected: bool | None = None


@router.put("/channels/{chat_id}", dependencies=[Depends(require_json)])
async def update_listened_channel(
    request: Request, db: Db, session: CsrfProtectedSession, chat_id: int, body: ChannelChanges
) -> dict[str, Any]:
    view = await _run(
        channels.update_channel(
            db,
            _listener(request),
            session.user_id,
            chat_id,
            listening=body.listening,
            approval_mode=body.approval_mode,
            copy_protected=body.copy_protected,
        )
    )
    return _channel_json(view)


def _channel_json(view: ListenedChannelView) -> dict[str, Any]:
    return {
        "chat_id": view.chat_id,
        "title": view.title,
        "username": view.username,
        "kind": view.kind.value,
        "joined": view.joined,
        "role": view.role.value if view.role is not None else None,
        "listening": view.listening,
        "approval_mode": view.approval_mode.value,
        "protected": view.protected,
        "copy_protected": view.copy_protected,
    }


def _when(at: datetime | None) -> str | None:
    return at.isoformat() if at is not None else None


def _listener_json(view: ListenerView) -> dict[str, Any]:
    account = view.account
    login = view.login
    return {
        "status": view.state.value,
        "account": (
            {
                "telegram_user_id": account.telegram_user_id,
                "name": account.display_name,
                "username": account.username,
            }
            if account is not None
            else None
        ),
        "connected_at": _when(view.connected_at),
        "last_post_at": _when(view.last_post_at),
        "expired_at": _when(view.expired_at),
        "last_error": view.last_error,
        "login": (
            {"step": login.step.value, "phone": login.phone, "expires_at": _when(login.expires_at)}
            if login is not None
            else None
        ),
    }
