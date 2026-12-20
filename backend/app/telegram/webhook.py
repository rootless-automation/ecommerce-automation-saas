import dataclasses
import hmac
import logging
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Request

from app import access_requests, albums, drafts, publishing_settings, review
from app.identity import resolve_operator
from app.jobs import Jobs
from app.listener import pickups
from app.log import log_context
from app.telegram.updates import (
    button_press,
    edited_channel_post,
    forwarded_content,
    is_forward,
    media_group_id,
    private_message,
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/telegram/webhook")
async def telegram_webhook(
    request: Request,
    secret_token: Annotated[str | None, Header(alias="X-Telegram-Bot-Api-Secret-Token")] = None,
) -> dict[str, Any]:
    """Fast path only: identify the operator, record the forward, enqueue, acknowledge."""
    expected: str = request.app.state.settings.telegram_webhook_secret
    if secret_token is None or not hmac.compare_digest(secret_token, expected):
        raise HTTPException(status_code=401, detail="Invalid secret token")

    update = await request.json()
    press = button_press(update) if isinstance(update, dict) else None
    if press is not None:
        async with request.app.state.sessionmaker() as session:
            if access_requests.is_access_press(press):
                await access_requests.handle_press(
                    session, request.app.state.jobs, request.app.state.settings, press
                )
            else:
                await review.handle_press(session, request.app.state.jobs, press)
        return {"ok": True}
    edited = edited_channel_post(update) if isinstance(update, dict) else None
    if edited is not None:
        async with request.app.state.sessionmaker() as session:
            await review.handle_edit(session, request.app.state.jobs, edited)
        return {"ok": True}
    incoming = private_message(update) if isinstance(update, dict) else None
    if incoming is None:
        return {"ok": True}

    async with request.app.state.sessionmaker() as session:
        user_id = await resolve_operator(session, incoming.sender_id)
        # The operator chat is the operator's own chat with the bot, not their listener
        # account's: alerts go there (and drafts, while they have no master channel).
        operator_chat_id = incoming.chat_id
        if user_id is None and (owner := await pickups.listener_owner(session, incoming.sender_id)):
            user_id, operator_chat_id = owner
        if user_id is None:
            # Strangers get no reply at all; log only that it happened.
            logger.info("ignored update from non-operator")
            return {"ok": True}

        with log_context(operator_id=user_id):
            settings = request.app.state.settings
            jobs = request.app.state.jobs
            dedup_window = timedelta(seconds=settings.telegram_update_dedup_window_seconds)
            match = pickups.match_forward if is_forward(incoming.message) else pickups.match_copy
            listened = await match(
                session,
                user_id,
                incoming.sender_id,
                incoming.message,
                within=timedelta(seconds=settings.listener_pickup_match_seconds),
            )
            if listened is None and not is_forward(incoming.message):
                # Only the listener's copy of a protected channel's post gets in without
                # being a forward (ADR-0013).
                logger.info("ignored operator message that is not a forward")
                return {"ok": True}
            content = forwarded_content(incoming.message)
            if content is None:
                logger.info("ignored forward of an unsupported kind")
                return {"ok": True}
            if listened is not None and listened.source_channel is not None:
                # A copy carries neither: they come from its marker and its pickup.
                content = dataclasses.replace(
                    content,
                    buttons=listened.buttons or [],
                    source_channel=listened.source_channel,
                )
            listened_channel_id = listened.listened_channel_id if listened else None
            approval_mode = await publishing_settings.approval_mode_for(
                session, user_id, listened_channel_id
            )
            group = media_group_id(incoming.message)
            if group is not None:
                await albums.receive_part(
                    session,
                    jobs,
                    settings,
                    user_id=user_id,
                    incoming=incoming,
                    media_group_id=group,
                    content=content,
                    operator_chat_id=operator_chat_id,
                    listened_channel_id=listened_channel_id,
                    approval_mode=approval_mode,
                )
                await _delete_listener_copy(jobs, listened)
                return {"ok": True}
            recorded = await drafts.record_forward(
                session,
                user_id=user_id,
                update_id=incoming.update_id,
                operator_chat_id=operator_chat_id,
                content=content,
                dedup_window=dedup_window,
                listened_channel_id=listened_channel_id,
                approval_mode=approval_mode,
            )
            await _delete_listener_copy(jobs, listened)
            if recorded is None:
                logger.info("ignored redelivered update whose draft is gone")
                return {"ok": True}
            draft_id, status = recorded
            with log_context(draft_id=draft_id):
                if status == drafts.DraftStatus.CONVERTING:
                    await jobs.defer_send_preview(draft_id)
                logger.info("forward recorded")
    return {"ok": True}


async def _delete_listener_copy(jobs: Jobs, listened: pickups.MatchedForward | None) -> None:
    """The listener's copy of the forward goes from its chat with the bot once the bot has
    it and the listener has recorded its IDs: here if the listener recorded them first."""
    if listened is not None and listened.delete_copy:
        await jobs.defer_delete_listener_forward(listened.pickup_id)
