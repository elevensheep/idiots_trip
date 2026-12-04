"""업무용 URL과 분리한 asyncpg 마이그레이션 환경. 앱에서는 호출하지 않는다."""

import asyncio
import logging

from alembic import context
from sqlalchemy import event, inspect
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from migrations.support import autogenerate_filters, target_metadata
from trip_app.core.config import Settings
from trip_app.core.database import build_connect_args


def configure(connection, settings: Settings) -> None:
    metadata = target_metadata(settings.db_schema)
    include_name, include_object = autogenerate_filters(settings.db_schema, metadata)
    context.configure(
        connection=connection,
        target_metadata=metadata,
        include_schemas=True,
        include_name=include_name,
        include_object=include_object,
        version_table_schema=settings.db_schema,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_offline(settings: Settings) -> None:
    context.configure(
        url=settings.normalized_database_url(migration=True),
        target_metadata=target_metadata(settings.db_schema),
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=True,
        version_table_schema=settings.db_schema,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_online(settings: Settings) -> None:
    for name in (
        "sqlalchemy.engine.Engine.trip_app_migration",
        "sqlalchemy.pool.impl.NullPool.trip_app_migration",
    ):
        logger = logging.getLogger(name)
        logger.handlers = [logging.NullHandler()]
        logger.propagate = False
    engine = create_async_engine(
        settings.normalized_database_url(migration=True),
        connect_args=build_connect_args(settings, migration=True),
        poolclass=NullPool,
        echo=False,
        hide_parameters=True,
        logging_name="trip_app_migration",
        pool_logging_name="trip_app_migration",
    )
    if settings.migration_db_connection_mode == "session":
        # 스키마 비교를 위한 dialect 초기화 전에 풀러가 전달하지 않는 설정을 적용한다.
        @event.listens_for(engine.sync_engine, "connect", insert=True)
        def configure_pooled_connection(connection, _record):
            connection.run_async(
                lambda raw: raw.execute(
                    "SET search_path TO pg_catalog; "
                    f"SET statement_timeout = {settings.migration_db_statement_timeout_ms}; "
                    f"SET lock_timeout = {settings.migration_db_lock_timeout_ms}"
                )
            )

    try:
        async with engine.connect() as connection:
            exists = await connection.run_sync(
                lambda sync: inspect(sync).has_schema(settings.db_schema)
            )
            if not exists:
                raise RuntimeError("업무 스키마를 별도 배포 절차에서 먼저 준비해야 합니다.")
            # schema 조회의 implicit transaction을 끝내 Alembic이 DDL transaction을 소유한다.
            await connection.rollback()
            await connection.run_sync(configure, settings)
    finally:
        await engine.dispose()


def main() -> None:
    try:
        settings = Settings()
        if settings.migration_database_url is None:
            raise RuntimeError("마이그레이션 전용 연결 설정이 필요합니다.")
        if context.is_offline_mode():
            run_offline(settings)
        else:
            asyncio.run(run_online(settings))
    except Exception:
        # 드라이버 오류·설정 오류가 DSN/SQL/비밀번호를 CLI traceback에 남기지 않게 한다.
        raise RuntimeError("마이그레이션 실패: 전용 연결·TLS·스키마·권한을 확인하세요.") from None


main()
