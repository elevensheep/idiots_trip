"""모임 API. 엔드포인트는 입력을 검증하고 업무 서비스에 전달한다."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Response
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.api.errors import error_responses
from trip_app.core.config import Settings
from trip_app.dependencies.auth import Principal, get_current_user
from trip_app.dependencies.config import get_settings
from trip_app.dependencies.db import get_db_session
from trip_app.meetings.schemas import (
    CreateMeeting,
    InviteView,
    JoinMeeting,
    Location,
    MeetingView,
    UpdateContext,
)
from trip_app.meetings.service import MeetingService

router = APIRouter(
    prefix="/meetings",
    tags=["meetings"],
    responses=error_responses(401, 403, 404, 409, 422, 500, 503, 504),
)
Actor = Annotated[Principal, Depends(get_current_user)]


def get_meeting_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> MeetingService:
    return MeetingService(session, settings)


Service = Annotated[MeetingService, Depends(get_meeting_service)]


@router.post("", response_model=MeetingView, status_code=201)
async def create_meeting(
    payload: CreateMeeting,
    actor: Actor,
    service: Service,
    idempotency_key: Annotated[UUID, Header()],
):
    return await service.create(actor, idempotency_key, payload)


@router.post("/join", response_model=MeetingView)
async def join_meeting(payload: JoinMeeting, actor: Actor, service: Service):
    return await service.join(actor, payload)


@router.get("/{meeting_id}", response_model=MeetingView)
async def get_meeting(meeting_id: UUID, actor: Actor, service: Service):
    return await service.get(meeting_id, actor)


@router.post("/{meeting_id}/invites", response_model=InviteView, status_code=201)
async def issue_invite(meeting_id: UUID, actor: Actor, service: Service, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return await service.issue_invite(meeting_id, actor)


@router.delete("/{meeting_id}/invites", status_code=204)
async def revoke_invite(meeting_id: UUID, actor: Actor, service: Service):
    await service.revoke_invite(meeting_id, actor)
    return Response(status_code=204)


@router.patch("/{meeting_id}/context", response_model=MeetingView)
async def update_context(meeting_id: UUID, payload: UpdateContext, actor: Actor, service: Service):
    return await service.update_context(meeting_id, actor, payload)


@router.put("/{meeting_id}/members/me/location", response_model=MeetingView)
async def update_location(meeting_id: UUID, payload: Location, actor: Actor, service: Service):
    return await service.update_location(meeting_id, actor, payload)


@router.delete("/{meeting_id}/members/me", status_code=204)
async def leave_meeting(meeting_id: UUID, actor: Actor, service: Service):
    await service.leave(meeting_id, actor)
    return Response(status_code=204)
