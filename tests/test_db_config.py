"""실제 DB 접속 없이 설정 계약과 안전한 오류를 검증한다."""

from secrets import token_urlsafe

import pytest
from pydantic import ValidationError
from sqlalchemy.engine import URL

from trip_app.core.config import Settings

LOCAL_URL = "postgresql://runtime:example-only@localhost:5432/postgres"
MIGRATION_URL = "postgresql://migrator:example-only@localhost:5432/postgres"


@pytest.fixture(autouse=True)
def no_dotenv(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)


def test_explicit_local_mode_and_initial_policy():
    settings = Settings()
    assert not settings.db_enabled
    assert settings.database_url is None
    assert settings.db_connection_mode == "session"
    assert settings.db_pool_mode == "null"
    assert settings.db_schema == "trip_app"
    assert settings.db_ssl_mode == "verify-full"


def test_url_and_activation_must_be_consistent():
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(db_enabled=True)
    with pytest.raises(ValidationError, match="DB_ENABLED"):
        Settings(database_url=LOCAL_URL)


def test_separate_runtime_and_migration_connections():
    settings = Settings(
        db_enabled=True,
        database_url=LOCAL_URL,
        migration_database_url=MIGRATION_URL,
    )
    assert settings.normalized_database_url().drivername == "postgresql+asyncpg"
    assert settings.normalized_database_url().username == "runtime"
    assert settings.normalized_database_url(migration=True).username == "migrator"
    assert settings.migration_db_connection_mode == "direct"
    assert settings.db_statement_timeout_ms != settings.migration_db_statement_timeout_ms
    assert LOCAL_URL not in repr(settings)
    assert "example-only" not in settings.model_dump_json()


def test_migration_only_configuration_does_not_enable_runtime_db():
    settings = Settings(migration_database_url=MIGRATION_URL)
    assert not settings.db_enabled
    with pytest.raises(ValueError, match="설정되지"):
        settings.normalized_database_url()


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+asyncpg"])
def test_supported_url_schemes(scheme):
    settings = Settings(db_enabled=True, database_url=LOCAL_URL.replace("postgresql", scheme, 1))
    assert settings.normalized_database_url().drivername == "postgresql+asyncpg"


@pytest.mark.parametrize(
    "url",
    [
        "sqlite:///db.sqlite",
        "postgresql+psycopg://user:password@localhost/db",
        "postgresql://user:password@/db",
        "postgresql://localhost/db",
        "postgresql://user:password@localhost",
        "postgresql://user:password@localhost:0/db",
        "postgresql://user:password@localhost:99999/db",
        "postgresql://user:password@localhost:bad/db",
        LOCAL_URL + "?sslmode=require",
        LOCAL_URL + "?options=-csearch_path%3Dauth",
        "private-secret-invalid-dsn",
    ],
)
def test_invalid_url_is_rejected_without_echoing_it(url):
    with pytest.raises(ValidationError) as error:
        Settings(db_enabled=True, database_url=url)
    assert url not in str(error.value)


@pytest.mark.parametrize(
    "schema",
    [
        "public",
        "auth",
        "storage",
        "realtime",
        "pg_catalog",
        "pg_temp",
        "information_schema",
        "extensions",
        "vault",
        "supabase_migrations",
        "graphql_public",
        "Bad",
        "a.b",
        "a;drop",
        "a" * 64,
        "",
        "1table",
    ],
)
def test_unsafe_or_managed_schemas_are_rejected(schema):
    with pytest.raises(ValidationError):
        Settings(db_schema=schema)


@pytest.mark.parametrize("mode", ["transaction", "unknown"])
@pytest.mark.parametrize("prefix", ["db", "migration_db"])
def test_unsupported_connection_modes(mode, prefix):
    with pytest.raises(ValidationError):
        Settings(**{f"{prefix}_connection_mode": mode})


def test_supabase_endpoint_mode_port_and_account_validation():
    # 접속하지 않는 endpoint 검증용 URL이다. 암호는 테스트 실행 때만 생성한다.
    password = token_urlsafe(16)
    pooled = URL.create(
        "postgresql",
        username="runtime.example",
        password=password,
        host="aws-x.pooler.supabase.com",
        port=5432,
        database="postgres",
    ).render_as_string(hide_password=False)
    direct = URL.create(
        "postgresql",
        username="runtime",
        password=password,
        host="db.example.supabase.co",
        port=5432,
        database="postgres",
    ).render_as_string(hide_password=False)
    assert Settings(db_enabled=True, database_url=pooled).db_connection_mode == "session"
    assert (
        Settings(
            db_enabled=True, database_url=direct, db_connection_mode="direct"
        ).db_connection_mode
        == "direct"
    )
    for values in [
        {"database_url": pooled, "db_connection_mode": "direct"},
        {"database_url": pooled.replace(":5432", ":6543")},
        {"database_url": pooled.replace("runtime.example", "runtime")},
        {"database_url": direct},
    ]:
        with pytest.raises(ValidationError):
            Settings(db_enabled=True, **values)


@pytest.mark.parametrize("prefix", ["db", "migration_db"])
@pytest.mark.parametrize("ssl_mode", ["disable", "require", "verify-ca"])
def test_production_requires_verified_tls(prefix, ssl_mode):
    kwargs = {"app_env": "production", f"{prefix}_ssl_mode": ssl_mode}
    if prefix == "db":
        kwargs.update(db_enabled=True, database_url=LOCAL_URL)
    else:
        kwargs["migration_database_url"] = MIGRATION_URL
    with pytest.raises(ValidationError, match="verify-full"):
        Settings(**kwargs)


def test_ca_path_must_exist_and_match_verification_mode(tmp_path):
    with pytest.raises(ValidationError, match="CA 인증서"):
        Settings(db_ssl_root_cert=tmp_path / "missing.pem")
    cert = tmp_path / "ca.pem"
    cert.write_text("certificate-content-validated-by-TLS-builder")
    assert Settings(db_ssl_root_cert=cert).db_ssl_root_cert == cert
    with pytest.raises(ValidationError, match="verify-ca"):
        Settings(db_ssl_root_cert=cert, db_ssl_mode="require")


@pytest.mark.parametrize(
    "field",
    [
        "db_max_concurrent_connections",
        "db_pool_size",
        "db_pool_recycle_seconds",
        "db_statement_timeout_ms",
        "db_lock_timeout_ms",
        "migration_db_statement_timeout_ms",
        "migration_db_lock_timeout_ms",
    ],
)
@pytest.mark.parametrize("value", [0, -1, True, 1.5])
def test_db_counts_are_bounded_positive_integers(field, value):
    with pytest.raises(ValidationError):
        Settings(**{field: value})


@pytest.mark.parametrize(
    "field",
    [
        "db_acquire_timeout_seconds",
        "db_pool_timeout_seconds",
        "db_connect_timeout_seconds",
        "db_command_timeout_seconds",
        "migration_db_connect_timeout_seconds",
    ],
)
@pytest.mark.parametrize("value", [0, -1, float("inf"), float("nan"), True])
def test_db_timeouts_are_finite_positive_seconds(field, value):
    with pytest.raises(ValidationError):
        Settings(**{field: value})


def test_queue_pool_is_finite_and_fits_active_limit():
    assert Settings(db_pool_mode="queue", db_max_overflow=0).db_max_overflow == 0
    with pytest.raises(ValidationError):
        Settings(db_pool_mode="queue", db_pool_size=3, db_max_overflow=2)
    with pytest.raises(ValidationError):
        Settings(db_max_overflow=-1)
    with pytest.raises(ValidationError):
        Settings(db_pool_mode="unbounded")
    # NullPool의 미사용 재사용 옵션이 활성 연결 상한을 바꾸지 않는다.
    assert Settings(db_pool_size=20, db_max_concurrent_connections=1).db_pool_mode == "null"


def test_sql_echo_is_rejected_to_protect_sensitive_sql():
    with pytest.raises(ValidationError, match="DB_ECHO"):
        Settings(db_echo=True)


def test_secret_environment_value_is_hidden_on_model_validation_failure(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", LOCAL_URL)
    with pytest.raises(ValidationError) as error:
        Settings()
    assert "example-only" not in str(error.value)


@pytest.mark.parametrize(
    "field",
    [
        "db_statement_timeout_ms",
        "db_lock_timeout_ms",
        "migration_db_statement_timeout_ms",
        "migration_db_lock_timeout_ms",
    ],
)
def test_postgresql_millisecond_integer_range(field):
    with pytest.raises(ValidationError):
        Settings(**{field: 2_147_483_648})
