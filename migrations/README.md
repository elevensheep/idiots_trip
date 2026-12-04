# 업무 DB 마이그레이션

`0001_participation`은 사용자·세션·모임·참여·초대·최소 여행 테이블을 만든다. 앱 시작 시 이 환경을 실행하지 않는다.
`MIGRATION_DATABASE_URL`은 필수이며 업무 URL로 자동 대체하지 않는다. 같은
`DB_SCHEMA`를 metadata와 Alembic version table·초기 revision에 적용한다. 배포 관리자가
해당 스키마와 최소 권한을 먼저 준비해야 하며 이 환경은 스키마를 자동 생성하지 않는다.
Supabase 관리 스키마는 설정에서 거절하고 자동 생성은 등록된 업무 테이블만 비교한다.

```bash
uv run --locked alembic history
uv run --locked alembic revision --autogenerate -m "변경 설명"
uv run --locked alembic upgrade head --sql
uv run --locked alembic upgrade head
```

`revision --autogenerate`는 DB를 읽는다. 도메인 모델을 추가할 때
`migrations/support.py`에서 모델 모듈을 명시적으로 import해 metadata에 등록한다.
생성 파일의 스키마·DDL·권한·잠금 영향을 검토한 후 명시적으로 적용한다. `upgrade`
명령은 DDL을 적용하므로 대상 프로젝트와 별도 마이그레이션 계정 확인이 필요하다.
설정만 바꿔 기존 데이터가 새 스키마로 이전되지는 않는다. 배포 환경마다 스키마가
다르다면 생성된 revision의 스키마 참조도 검토해야 한다. 미등록 기존 테이블은 자동
삭제 대상으로 만들지 않으므로 소유 테이블 제거는 revision에서 명시적으로 작성한다.

실제 연결값·비밀번호는 저장하거나 출력하지 않는다. 전체 실행 안내와 DB 통합 테스트
절차는 [루트 README](../README.md)를 따른다.

초기 revision은 설정된 업무 스키마를 동적으로 참조한다. DDL 연결의 search_path는 pg_catalog로 두고 업무 스키마를 명시하여 Alembic이 기본 스키마 생략 규칙 때문에 업무 테이블을 중복 생성 대상으로 판단하지 않도록 한다. 로컬 전용 PostgreSQL에서 upgrade → check → downgrade base → upgrade를 검증하며 원격 DDL은 자동 실행하지 않는다.
