"""업무 모델의 공통 metadata. 실제 스키마는 DB 설정으로 번역한다."""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

APP_SCHEMA_TOKEN = "app"
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """도메인 모델은 이 클래스를 상속한다. 업무 테이블은 아직 정의하지 않는다."""

    metadata = MetaData(schema=APP_SCHEMA_TOKEN, naming_convention=NAMING_CONVENTION)
