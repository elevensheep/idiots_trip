"""원격 DB에 접근하지 않는 metadata·Alembic 범위 검증."""

from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Column, ForeignKey, Integer, MetaData, Table

from migrations.support import autogenerate_filters, target_metadata
from trip_app.core.models import APP_SCHEMA_TOKEN, NAMING_CONVENTION, Base

ROOT = Path(__file__).resolve().parents[1]


def test_base_has_schema_and_stable_constraint_names():
    assert Base.metadata.schema == APP_SCHEMA_TOKEN
    metadata = MetaData(schema=APP_SCHEMA_TOKEN, naming_convention=NAMING_CONVENTION)
    table = Table("sample", metadata, Column("id", Integer, primary_key=True))
    assert table.primary_key.name == "pk_sample"
    assert {table.schema for table in Base.metadata.tables.values()} == {APP_SCHEMA_TOKEN}


def test_target_metadata_translates_schema_and_foreign_keys(monkeypatch):
    metadata = MetaData(schema=APP_SCHEMA_TOKEN, naming_convention=NAMING_CONVENTION)
    Table("parent", metadata, Column("id", Integer, primary_key=True))
    Table(
        "child",
        metadata,
        Column("parent_id", Integer, ForeignKey(f"{APP_SCHEMA_TOKEN}.parent.id")),
    )
    monkeypatch.setattr(Base, "metadata", metadata)
    target = target_metadata("custom_business")
    assert set(target.tables) == {"custom_business.parent", "custom_business.child"}
    foreign_key = next(iter(target.tables["custom_business.child"].foreign_keys))
    assert foreign_key.column.table.schema == "custom_business"
    assert metadata.schema == APP_SCHEMA_TOKEN


def test_target_metadata_rejects_models_outside_business_schema(monkeypatch):
    metadata = MetaData()
    Table("managed", metadata, Column("id", Integer), schema="auth")
    monkeypatch.setattr(Base, "metadata", metadata)
    with pytest.raises(RuntimeError, match="공통 업무 스키마"):
        target_metadata("trip_app")


def test_autogeneration_excludes_management_and_unregistered_tables():
    metadata = MetaData(schema="trip_app")
    table = Table("owned", metadata, Column("id", Integer))
    include_name, include_object = autogenerate_filters("trip_app", metadata)
    assert include_name("trip_app", "schema", {})
    for schema in (None, "auth", "storage", "public", "realtime"):
        assert not include_name(schema, "schema", {})
    assert include_name("owned", "table", {"schema_name": "trip_app"})
    assert not include_name("foreign", "table", {"schema_name": "trip_app"})
    assert not include_name("owned", "table", {"schema_name": "auth"})
    assert include_object(table, "owned", "table", False, None)
    unknown = Table("foreign", metadata)
    assert not include_object(unknown, "foreign", "table", True, None)
    empty_name, _ = autogenerate_filters("trip_app", MetaData())
    assert not empty_name("legacy_table", "table", {"schema_name": "trip_app"})


def test_alembic_history_does_not_need_database_configuration():
    output = StringIO()
    config = Config(str(ROOT / "alembic.ini"), stdout=output)
    command.history(config)
    assert "(head)" in output.getvalue()


def test_offline_upgrade_uses_business_schema_without_connection(monkeypatch):
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://user:secret@localhost:5432/test")
    monkeypatch.setenv("DB_SCHEMA", "custom_business")
    output = StringIO()
    config = Config(str(ROOT / "alembic.ini"), output_buffer=output)
    command.upgrade(config, "head", sql=True)
    assert "BEGIN" in output.getvalue()
    assert "secret" not in output.getvalue()


def test_migration_requires_separate_url_and_hides_configuration(monkeypatch):
    secret = "sensitive-migration-password"
    monkeypatch.setenv("DATABASE_URL", f"postgresql://user:{secret}@localhost:5432/test")
    config = Config(str(ROOT / "alembic.ini"))
    with pytest.raises(RuntimeError) as error:
        command.upgrade(config, "head", sql=True)
    assert secret not in str(error.value)
    assert "마이그레이션 실패" in str(error.value)
