"""모임의 추천 실행과 저장한 결과 조회."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Response
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.agents.schemas import RecommendationView
from trip_app.agents.service import RecommendationService
from trip_app.api.errors import error_responses
from trip_app.core.exceptions import AppNotReadyError
from trip_app.core.resources import AppResources
from trip_app.dependencies.auth import Principal, get_current_user
from trip_app.dependencies.db import get_db_session
from trip_app.dependencies.resources import get_resources

router = APIRouter(
    prefix="/meetings/{meeting_id}/recommendations",
    tags=["recommendations"],
    responses=error_responses(401, 403, 404, 409, 422, 500, 503, 504),
)
Actor = Annotated[Principal, Depends(get_current_user)]


def get_recommendation_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    resources: Annotated[AppResources, Depends(get_resources)],
) -> RecommendationService:
    graph = resources.recommendation_graph
    if graph is None:
        raise AppNotReadyError
    return RecommendationService(session, resources.settings, graph)


Service = Annotated[RecommendationService, Depends(get_recommendation_service)]


@router.post("", status_code=201, response_model=RecommendationView)
async def start_recommendation(
    meeting_id: UUID,
    actor: Actor,
    service: Service,
    response: Response,
    idempotency_key: Annotated[UUID, Header()],
):
    response.headers["Cache-Control"] = "no-store"
    return await service.start(meeting_id, idempotency_key, actor)


@router.get("/{run_id}", response_model=RecommendationView)
async def get_recommendation(meeting_id: UUID, run_id: UUID, actor: Actor, service: Service):
    return await service.get(meeting_id, run_id, actor)
