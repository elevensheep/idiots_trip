"""모임의 최종 선택 API."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.api.errors import error_responses
from trip_app.core.config import Settings
from trip_app.decisions.schemas import ConfirmDecision, DecisionView
from trip_app.decisions.service import DecisionService
from trip_app.dependencies.auth import Principal, get_current_user
from trip_app.dependencies.config import get_settings
from trip_app.dependencies.db import get_db_session

router = APIRouter(
    prefix="/meetings/{meeting_id}/decisions",
    tags=["decisions"],
    responses=error_responses(401, 403, 404, 422, 500, 503, 504),
)
Actor = Annotated[Principal, Depends(get_current_user)]


def get_decision_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> DecisionService:
    return DecisionService(session, settings)


Service = Annotated[DecisionService, Depends(get_decision_service)]


@router.post("", response_model=DecisionView, status_code=201, responses=error_responses(409))
async def confirm_decision(
    meeting_id: UUID, payload: ConfirmDecision, actor: Actor, service: Service
):
    return await service.confirm(meeting_id, actor, payload)


@router.get("/{decision_id}", response_model=DecisionView)
async def get_decision(meeting_id: UUID, decision_id: UUID, actor: Actor, service: Service):
    return await service.get(meeting_id, decision_id, actor)
