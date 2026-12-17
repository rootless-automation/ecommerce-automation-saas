"""Portal API for merchant connections: read the status, save what the operator pasted
(cookies, an API key), test, disconnect and wipe. Responses carry the status and non-secret
details only, never the credentials."""

import json
from datetime import datetime
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from app import connections
from app.connections import ConnectionView
from app.links.merchants import CredentialsRefused, MerchantAdapter, adapter_for
from app.portal.api import CsrfProtectedSession, CurrentSession, Db, require_json
from app.vault import Vault, VaultError, VaultLocked

router = APIRouter(prefix="/api/connections")


def _adapter(request: Request, merchant: str) -> MerchantAdapter:
    http: httpx.AsyncClient = request.app.state.merchant_http
    adapter = adapter_for(merchant, http)
    if adapter is None:
        raise HTTPException(status_code=404, detail="No such merchant")
    return adapter


def _vault(request: Request) -> Vault:
    vault: Vault = request.app.state.vault
    return vault


Adapter = Annotated[MerchantAdapter, Depends(_adapter)]
VaultDep = Annotated[Vault, Depends(_vault)]


NOT_A_PASTE = 'Send {"credentials": "<what the credential form asks for, as text>"}.'


async def _pasted(request: Request) -> str:
    """What the operator pasted into the credential form, as they pasted it. Read by hand:
    FastAPI's own validation errors echo the request body, which would send the secret
    back. "cookies" is the field's earlier name, which the portal still sends."""
    try:
        body = json.loads(await request.body())
    except ValueError:
        body = None
    pasted = body.get("credentials", body.get("cookies")) if isinstance(body, dict) else None
    if not isinstance(pasted, str):
        raise HTTPException(status_code=422, detail=NOT_A_PASTE)
    return pasted


@router.get("/{merchant}")
async def read_connection(db: Db, session: CurrentSession, adapter: Adapter) -> dict[str, Any]:
    return _connection_json(adapter, await connections.view(db, session.user_id, adapter))


@router.put("/{merchant}", dependencies=[Depends(require_json)])
async def save_connection(
    request: Request,
    db: Db,
    vault: VaultDep,
    session: CsrfProtectedSession,
    adapter: Adapter,
    pasted: Annotated[str, Depends(_pasted)],
) -> dict[str, Any]:
    try:
        saved = await connections.save(
            db, vault, request.app.state.jobs, session.user_id, adapter, pasted
        )
    except CredentialsRefused as refused:
        raise HTTPException(status_code=422, detail=refused.reason) from refused
    except VaultLocked as locked:
        raise _vault_locked() from locked
    return _connection_json(adapter, saved)


@router.post("/{merchant}/test")
async def test_connection(
    request: Request, db: Db, vault: VaultDep, session: CsrfProtectedSession, adapter: Adapter
) -> dict[str, Any]:
    try:
        result = await connections.verify(
            db, vault, request.app.state.jobs, session.user_id, adapter
        )
    except connections.NotConnected as error:
        raise HTTPException(
            status_code=409,
            detail=f"Paste your {adapter.credential_form.paste} first: {adapter.name} isn't "
            "connected.",
        ) from error
    except VaultLocked as locked:
        raise _vault_locked() from locked
    except VaultError as error:
        raise HTTPException(
            status_code=409,
            detail=f"Your saved {adapter.credential_form.paste} can't be read any more. "
            "Please connect again.",
        ) from error
    return {
        "connection": _connection_json(adapter, result.connection),
        "affiliate_url": result.affiliate_url,
        "error": result.error,
    }


@router.delete("/{merchant}", status_code=204)
async def disconnect(db: Db, session: CsrfProtectedSession, adapter: Adapter) -> None:
    await connections.disconnect(db, session.user_id, adapter)


def _vault_locked() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail="The server can't store connections yet: its encryption key is not set.",
    )


def _connection_json(adapter: MerchantAdapter, view: ConnectionView) -> dict[str, Any]:
    def when(at: datetime | None) -> str | None:
        return at.isoformat() if at is not None else None

    return {
        "merchant": adapter.id,
        "name": adapter.name,
        "status": view.state.value,
        "connected_at": when(view.connected_at),
        "last_verified_at": when(view.last_verified_at),
        "last_checked_at": when(view.last_checked_at),
        "expired_at": when(view.expired_at),
        "last_error": view.last_error,
        "credential_form": {
            "label": adapter.credential_form.label,
            "instructions": adapter.credential_form.instructions,
            "paste": adapter.credential_form.paste,
            "input": adapter.credential_form.input,
            "placeholder": adapter.credential_form.placeholder,
        },
    }
