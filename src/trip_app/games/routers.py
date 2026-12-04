"""모임별 게임 라운드와 본인 입력 API."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.api.errors import error_responses
from trip_app.core.config import Settings
from trip_app.dependencies.auth import Principal, get_current_user
from trip_app.dependencies.config import get_settings
from trip_app.dependencies.db import get_db_session
from trip_app.games.rounds import GameRoundView
from trip_app.games.schemas import CreateGameRound, SubmitGameInput
from trip_app.games.service import GameService

router = APIRouter(
    prefix="/meetings/{meeting_id}/games",
    tags=["games"],
    responses=error_responses(401, 403, 404, 409, 422, 500, 503, 504),
)
Actor = Annotated[Principal, Depends(get_current_user)]


def get_game_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> GameService:
    return GameService(session, settings)


Service = Annotated[GameService, Depends(get_game_service)]


@router.post("", response_model=GameRoundView, status_code=201)
async def create_game(meeting_id: UUID, payload: CreateGameRound, actor: Actor, service: Service):
    return await service.create(meeting_id, actor, payload)


@router.get("", response_model=GameRoundView | None)
async def get_current_game(meeting_id: UUID, actor: Actor, service: Service):
    return await service.current(meeting_id, actor)


@router.get("/{round_id}", response_model=GameRoundView)
async def get_game(meeting_id: UUID, round_id: UUID, actor: Actor, service: Service):
    return await service.get(meeting_id, round_id, actor)


@router.put("/{round_id}/submission", response_model=GameRoundView)
async def submit_game(
    meeting_id: UUID, round_id: UUID, payload: SubmitGameInput, actor: Actor, service: Service
):
    return await service.submit(meeting_id, round_id, actor, payload)


@router.delete("/{round_id}", status_code=204)
async def cancel_game(meeting_id: UUID, round_id: UUID, actor: Actor, service: Service):
    await service.cancel(meeting_id, round_id, actor)
