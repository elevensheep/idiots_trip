"""요청별 세션 주입. 독립 task는 Database.session()으로 각자 세션을 연다."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from trip_app.core.database import Database
from trip_app.core.exceptions import DatabaseNotConfiguredError
from trip_app.core.resources import AppResources
from trip_app.dependencies.resources import get_resources


def get_database(resources: Annotated[AppResources, Depends(get_resources)]) -> Database:
    if resources.database is None:
        raise DatabaseNotConfiguredError
    return resources.database


async def get_db_session(
    database: Annotated[Database, Depends(get_database)],
) -> AsyncIterator[AsyncSession]:
    """성공 시 자동 commit하지 않는다. 미완료 트랜잭션은 닫을 때 정리한다."""
    async with database.session() as session:
        yield session
