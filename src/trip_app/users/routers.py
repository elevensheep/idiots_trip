"""게스트 발급·본인 조회·현재 세션 폐기."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.api.errors import error_responses
from trip_app.core.config import Settings
from trip_app.dependencies.auth import get_current_user, get_session_to_revoke
from trip_app.dependencies.config import get_settings
from trip_app.dependencies.db import get_db_session
from trip_app.users.schemas import GuestSessionCreate, SessionIssued, UserView
from trip_app.users.service import Principal, UserService

router = APIRouter(prefix="/users", tags=["users"], responses=error_responses(422, 500, 503, 504))
SessionDependency = Annotated[AsyncSession, Depends(get_db_session)]
SettingsDependency = Annotated[Settings, Depends(get_settings)]


@router.post("/sessions", status_code=201, response_model=SessionIssued)
async def create_guest(
    body: GuestSessionCreate,
    session: SessionDependency,
    settings: SettingsDependency,
    response: Response,
) -> SessionIssued:
    response.headers["Cache-Control"] = "no-store"
    return await UserService(session, settings).issue_guest(body.display_name)


@router.get("/me", response_model=UserView, responses=error_responses(401))
async def current_user(principal: Annotated[Principal, Depends(get_current_user)]) -> UserView:
    return UserView(id=principal.user_id, display_name=principal.display_name)


@router.delete("/sessions/current", status_code=204, responses=error_responses(401))
async def revoke_session(
    principal: Annotated[Principal, Depends(get_session_to_revoke)],
    session: SessionDependency,
    settings: SettingsDependency,
) -> Response:
    await UserService(session, settings).revoke(principal)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
