"""여행별 타임라인 조회 API."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.api.errors import error_responses
from trip_app.core.config import Settings
from trip_app.dependencies.auth import Principal, get_current_user
from trip_app.dependencies.config import get_settings
from trip_app.dependencies.db import get_db_session
from trip_app.timeline.schemas import TimelinePage
from trip_app.timeline.service import TimelineService

router = APIRouter(
    prefix="/trips",
    tags=["timeline"],
    responses=error_responses(401, 403, 404, 422, 500, 503, 504),
)
Actor = Annotated[Principal, Depends(get_current_user)]


def get_timeline_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TimelineService:
    return TimelineService(session, settings)


Service = Annotated[TimelineService, Depends(get_timeline_service)]


@router.get("/{trip_id}/timeline", response_model=TimelinePage)
async def get_timeline(
    trip_id: UUID,
    actor: Actor,
    service: Service,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(min_length=1, max_length=512)] = None,
):
    return await service.page(trip_id, actor, limit, cursor)
