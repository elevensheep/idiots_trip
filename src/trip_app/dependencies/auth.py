"""검증된 기기 세션만 행위자로 사용하고 인증 조회 연결은 바로 반환한다."""

from typing import Annotated

from fastapi import Depends
from starlette.requests import HTTPConnection

from trip_app.core.config import Settings
from trip_app.core.database import Database
from trip_app.dependencies.config import get_settings
from trip_app.dependencies.db import get_database
from trip_app.users.service import Principal, UserService, unauthorized


def _bearer(connection: HTTPConnection) -> str:
    value = connection.headers.get("authorization", "")
    scheme, separator, token = value.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token or len(token) > 256:
        raise unauthorized()
    return token


async def _authenticate(
    connection: HTTPConnection, database: Database, settings: Settings, *, allow_revoked: bool
) -> Principal:
    token = _bearer(connection)
    async with database.session() as session:
        return await UserService(session, settings).authenticate(token, allow_revoked=allow_revoked)


async def get_current_user(
    connection: HTTPConnection,
    database: Annotated[Database, Depends(get_database)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Principal:
    return await _authenticate(connection, database, settings, allow_revoked=False)


async def get_session_to_revoke(
    connection: HTTPConnection,
    database: Annotated[Database, Depends(get_database)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Principal:
    # 폐기한 토큰은 자기 자신을 다시 폐기하는 요청에만 허용한다.
    return await _authenticate(connection, database, settings, allow_revoked=True)
