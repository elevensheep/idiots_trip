"""앱 설정. 제공자와 모델 선택은 이 설정의 범위에 포함하지 않는다."""

import os
import re
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

import httpx2
from pydantic import (
    BeforeValidator,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


def _reject_boolean(value: object) -> object:
    if isinstance(value, bool):
        raise ValueError("boolean values are not allowed")
    return value


PositiveCount = Annotated[int, BeforeValidator(_reject_boolean), Field(gt=0)]
WaitingCount = Annotated[int, BeforeValidator(_reject_boolean), Field(ge=0)]
PositiveSeconds = Annotated[
    float, BeforeValidator(_reject_boolean), Field(gt=0, allow_inf_nan=False)
]
DatabaseMilliseconds = Annotated[
    int, BeforeValidator(_reject_boolean), Field(gt=0, le=2_147_483_647)
]
ConnectionMode = Literal["session", "direct"]
SSLMode = Literal["disable", "require", "verify-ca", "verify-full"]
_SCHEMA = re.compile(r"[a-z][a-z0-9_]{0,62}\Z")
_MANAGED_SCHEMAS = {
    "public",
    "auth",
    "storage",
    "realtime",
    "supabase_functions",
    "supabase_migrations",
    "graphql",
    "graphql_public",
    "extensions",
    "vault",
    "pgbouncer",
    "information_schema",
    "net",
    "cron",
    "pgsodium",
    "pgsodium_masks",
}


def _database_url(value: SecretStr) -> URL:
    """드라이버를 통일하고 파싱 오류에 원문 DSN을 포함하지 않는다."""
    try:
        url = make_url(value.get_secret_value())
        valid = (
            url.drivername in {"postgres", "postgresql", "postgresql+asyncpg"}
            and bool(url.host)
            and bool(url.username)
            and bool(url.database)
            and not url.query
            and (url.port is None or 0 < url.port <= 65535)
        )
    except (ArgumentError, ValueError, TypeError):
        valid = False
    if not valid:
        raise ValueError("PostgreSQL URL 형식 오류: query 옵션은 별도 설정을 쓰세요.") from None
    return url.set(drivername="postgresql+asyncpg")


class EnvironmentSettings(BaseSettings):
    """업무 API와 HTTP 전달 프로세스의 공통 실행 환경."""

    model_config = SettingsConfigDict(
        env_prefix="",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        hide_input_in_errors=True,
    )

    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value


class GatewaySettings(EnvironmentSettings):
    """앱 요청을 Celery를 통해 FastAPI로 전달하는 설정."""

    celery_broker_url: SecretStr = Field(default="redis://127.0.0.1:6379/0", repr=False)
    celery_result_backend: SecretStr = Field(default="redis://127.0.0.1:6379/1", repr=False)
    api_upstream_scheme: Literal["http", "https"] = "http"
    api_upstream_host: str = "127.0.0.1"
    api_upstream_port: Annotated[int, BeforeValidator(_reject_boolean), Field(ge=1, le=65535)] = (
        8001
    )
    api_upstream_url: str | None = None
    api_forward_timeout_seconds: PositiveSeconds = 45.0

    @field_validator("api_upstream_host")
    @classmethod
    def validate_api_upstream_host(cls, value: str) -> str:
        if value and not any(char.isspace() or char in "/\\@%?#" for char in value):
            try:
                if httpx2.URL(scheme="http", host=value).host:
                    return value
            except httpx2.InvalidURL:
                pass
        raise ValueError("API_UPSTREAM_HOST에는 호스트 이름이나 IP 주소만 지정하세요.") from None

    @field_validator("api_upstream_url")
    @classmethod
    def validate_api_upstream_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            url = urlsplit(value)
            if (
                url.scheme in {"http", "https"}
                and url.hostname
                and url.port != 0
                and url.username is None
                and url.path in {"", "/"}
                and not url.query
                and not url.fragment
            ):
                return value.rstrip("/")
        except ValueError:
            pass
        raise ValueError("API_UPSTREAM_URL에는 FastAPI 서버의 HTTP origin을 지정하세요.") from None

    @property
    def api_upstream_origin(self) -> httpx2.URL:
        if self.api_upstream_url is not None:
            return httpx2.URL(self.api_upstream_url)
        return httpx2.URL(
            scheme=self.api_upstream_scheme,
            host=self.api_upstream_host,
            port=self.api_upstream_port,
        )

    @field_validator("celery_broker_url", "celery_result_backend")
    @classmethod
    def validate_celery_url(cls, value: SecretStr) -> SecretStr:
        try:
            url = urlsplit(value.get_secret_value())
            if (
                url.scheme in {"redis", "rediss"}
                and url.hostname
                and url.port != 0
                and not url.query
                and not url.fragment
                and (not url.path or re.fullmatch(r"/[0-9]*", url.path))
            ):
                return value
        except ValueError:
            pass
        raise ValueError(
            "Celery에는 query 없는 redis:// 또는 rediss:// URL을 지정하세요."
        ) from None


class Settings(EnvironmentSettings):
    """업무 FastAPI, 추천 제공자와 데이터베이스 설정."""

    llm_pool_size: PositiveCount = 2
    llm_max_waiters: WaitingCount = 8
    llm_acquire_timeout_seconds: PositiveSeconds = 5.0
    llm_call_timeout_seconds: PositiveSeconds = 30.0
    shutdown_grace_seconds: PositiveSeconds = 5.0

    recommendation_model: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] | None
    ) = None
    gemini_api_key: SecretStr | None = Field(default=None, repr=False)
    google_maps_api_key: SecretStr | None = Field(default=None, repr=False)
    tavily_api_key: SecretStr | None = Field(default=None, repr=False)
    recommendation_tool_timeout_seconds: Annotated[PositiveSeconds, Field(le=30)] = 8.0

    guest_session_ttl_seconds: PositiveCount = 2592000
    invite_ttl_seconds: PositiveCount = 86400
    gps_max_age_seconds: PositiveSeconds = 60
    gps_max_accuracy_meters: PositiveSeconds = 50
    gps_max_future_seconds: PositiveSeconds = 10

    # URL을 주는 것만으로 외부 연결이 켜지지 않는다. 로컬 기반 모드는 명시적으로 유지한다.
    db_enabled: bool = False
    database_url: SecretStr | None = Field(default=None, repr=False)
    db_connection_mode: ConnectionMode = "session"
    db_schema: str = "trip_app"
    db_ssl_mode: SSLMode = "verify-full"
    db_ssl_root_cert: Path | None = None
    db_pool_mode: Literal["null", "queue"] = "null"
    db_max_concurrent_connections: PositiveCount = 4
    db_acquire_timeout_seconds: PositiveSeconds = 5.0
    db_pool_size: PositiveCount = 2
    db_max_overflow: WaitingCount = 0
    db_pool_timeout_seconds: PositiveSeconds = 5.0
    db_pool_recycle_seconds: PositiveCount = 300
    db_pool_pre_ping: bool = True
    db_connect_timeout_seconds: PositiveSeconds = 10.0
    db_command_timeout_seconds: PositiveSeconds = 30.0
    db_statement_timeout_ms: DatabaseMilliseconds = 30000
    db_lock_timeout_ms: DatabaseMilliseconds = 5000
    db_echo: bool = False

    migration_database_url: SecretStr | None = Field(default=None, repr=False)
    migration_db_connection_mode: ConnectionMode = "direct"
    migration_db_ssl_mode: SSLMode = "verify-full"
    migration_db_ssl_root_cert: Path | None = None
    migration_db_connect_timeout_seconds: PositiveSeconds = 10.0
    migration_db_statement_timeout_ms: DatabaseMilliseconds = 120000
    migration_db_lock_timeout_ms: DatabaseMilliseconds = 10000

    @field_validator("database_url", "migration_database_url", mode="before")
    @classmethod
    def wrap_secret(cls, value: object) -> object:
        return SecretStr(value) if isinstance(value, str) else value

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def validate_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            _database_url(value)
        return value

    @field_validator("db_schema")
    @classmethod
    def validate_schema(cls, value: str) -> str:
        if (
            not _SCHEMA.fullmatch(value)
            or value in _MANAGED_SCHEMAS
            or value.startswith(("pg_", "supabase_"))
        ):
            raise ValueError("업무 전용 소문자 PostgreSQL 스키마 이름을 지정하세요.")
        return value

    @field_validator("db_ssl_root_cert", "migration_db_ssl_root_cert")
    @classmethod
    def validate_certificate_path(cls, value: Path | None) -> Path | None:
        if value is not None and (not value.is_file() or not os.access(value, os.R_OK)):
            raise ValueError("읽을 수 있는 CA 인증서 파일을 지정하세요.")
        return value

    @model_validator(mode="after")
    def validate_recommendation_settings(self) -> Self:
        if self.recommendation_model and (
            self.gemini_api_key is None or not self.gemini_api_key.get_secret_value().strip()
        ):
            raise ValueError("RECOMMENDATION_MODEL을 사용하려면 GEMINI_API_KEY를 설정하세요.")
        return self

    @model_validator(mode="after")
    def validate_database_settings(self) -> Self:
        if self.db_enabled and self.database_url is None:
            raise ValueError("DB_ENABLED=true이면 DATABASE_URL이 필요합니다.")
        if not self.db_enabled and self.database_url is not None:
            raise ValueError("DATABASE_URL을 사용하려면 DB_ENABLED=true를 명시하세요.")
        if self.db_pool_mode == "queue" and (
            self.db_pool_size + self.db_max_overflow > self.db_max_concurrent_connections
        ):
            raise ValueError("queue 풀 크기와 overflow 합은 활성 연결 상한 이하여야 합니다.")
        if self.db_echo:
            raise ValueError("SQL·바인딩 값 노출을 막기 위해 DB_ECHO=true는 지원하지 않습니다.")
        for migration in (False, True):
            prefix = "migration_db" if migration else "db"
            secret = self.migration_database_url if migration else self.database_url
            ssl_mode = getattr(self, f"{prefix}_ssl_mode")
            root_cert = getattr(self, f"{prefix}_ssl_root_cert")
            if root_cert is not None and ssl_mode not in {"verify-ca", "verify-full"}:
                raise ValueError("CA 인증서는 verify-ca 또는 verify-full 모드에서만 사용합니다.")
            if secret is None:
                continue
            if self.app_env == "production" and ssl_mode != "verify-full":
                raise ValueError("운영 DB 연결에는 verify-full TLS가 필요합니다.")
            url = _database_url(secret)
            mode = getattr(self, f"{prefix}_connection_mode")
            host = (url.host or "").lower()
            # 알려진 Supabase endpoint는 모드·포트·프로젝트 계정까지 교차 확인한다.
            if url.port == 6543:
                raise ValueError("transaction 풀러 포트는 지원하지 않습니다.")
            if host.endswith(".pooler.supabase.com"):
                if mode != "session" or url.port not in {None, 5432}:
                    raise ValueError("Supabase 공유 풀러는 session 모드의 5432 포트를 사용하세요.")
                if "." not in (url.username or ""):
                    raise ValueError("Supabase 공유 풀러의 프로젝트별 계정을 지정하세요.")
            elif host.startswith("db.") and host.endswith(".supabase.co"):
                if mode != "direct" or url.port not in {None, 5432}:
                    raise ValueError("Supabase 직접 연결 URL과 direct 모드를 일치시키세요.")
        return self

    def normalized_database_url(self, *, migration: bool = False) -> URL:
        """엔진 조립용 URL. 호출자는 URL이나 반환값을 로그에 기록하지 않는다."""
        value = self.migration_database_url if migration else self.database_url
        if value is None:
            raise ValueError("DB 연결 URL이 설정되지 않았습니다.")
        return _database_url(value)
