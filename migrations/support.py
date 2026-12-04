"""Alembic 대상 스키마와 자동 생성 범위를 제한한다."""

from collections.abc import Callable
from typing import Any

from sqlalchemy import MetaData

from trip_app.core.models import APP_SCHEMA_TOKEN, Base
from trip_app.decisions import models as decision_models  # noqa: F401
from trip_app.games import models as game_models  # noqa: F401
from trip_app.histories import models as history_models  # noqa: F401
from trip_app.meetings import models as meeting_models  # noqa: F401
from trip_app.timeline import models as timeline_models  # noqa: F401
from trip_app.trips import models as trip_models  # noqa: F401
from trip_app.users import models as user_models  # noqa: F401


def target_metadata(schema: str) -> MetaData:
    """Alembic은 schema_translate_map 대신 실제 스키마의 metadata를 비교한다."""
    metadata = MetaData(schema=schema, naming_convention=Base.metadata.naming_convention)
    for table in Base.metadata.tables.values():
        if table.schema != APP_SCHEMA_TOKEN:
            raise RuntimeError("업무 모델은 공통 업무 스키마를 사용해야 합니다.")
        table.to_metadata(
            metadata,
            schema=schema,
            referred_schema_fn=lambda _table, _schema, _constraint, referred: (
                schema if referred == APP_SCHEMA_TOKEN else referred
            ),
        )
    return metadata


def autogenerate_filters(
    schema: str, metadata: MetaData
) -> tuple[Callable[..., bool], Callable[..., bool]]:
    """관리 스키마·미등록 테이블을 읽거나 삭제 대상으로 생성하지 않는다."""
    table_names = {table.name for table in metadata.tables.values()}

    def include_name(name: str | None, type_: str, parent_names: dict[str, Any]) -> bool:
        if type_ == "schema":
            return name == schema
        if type_ == "table":
            return parent_names.get("schema_name") == schema and name in table_names
        return True

    def include_object(
        object_: Any, name: str | None, type_: str, reflected: bool, compare_to: Any
    ) -> bool:
        if type_ == "table":
            return object_.schema == schema and name in table_names
        return True

    return include_name, include_object
