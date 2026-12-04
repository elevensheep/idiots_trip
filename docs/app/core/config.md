# config: 환경 설정

`src/trip_app/core/config.py`는 환경별 설정을 읽고 검증해 불변에 가까운 설정 객체를 제공한다. Pydantic Settings로 앱·LLM 풀·추천 모델·지도 및 검색 도구·업무 DB·마이그레이션 설정을 읽는다. 환경 변수·선택적 `.env`를 앱 시작 시 검증하고 불변 객체를 주입한다. 추가 LLM 제공자·전송·재시도 및 체크포인트 설정은 후속 계약이다. 초기값과 실행법은 [실행 안내](../../../README.md#환경-설정)를 따른다.

## 설정 항목

| 구분 | 변수명 제안 | 검증·운영 기준 |
| --- | --- | --- |
| 앱 | `APP_ENV`, `LOG_LEVEL` | 환경·로그 수준 허용값 확인 |
| 업무 DB | 아래 DB 설정 표 | Supabase PostgreSQL 연결·스키마·TLS·시간 제한·앱 풀 정책을 한곳에서 검증 |
| 추천 모델 | `RECOMMENDATION_MODEL`, `GEMINI_API_KEY` | 업무 FastAPI에서 사용할 함수 호출 지원 Gemini 모델 이름과 Gemini Developer API 키 |
| LLM 풀 | `LLM_POOL_SIZE`, `LLM_MAX_WAITERS`, `LLM_ACQUIRE_TIMEOUT_SECONDS` | 동시 사용·대기열·대기 시간에 유한한 상한 적용 |
| LLM 호출 | `LLM_CALL_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES` | 실행 전체 제한 시간 안에서 재시도, 재시도 횟수는 0 이상 |
| LLM 전송 | `LLM_HTTP_MAX_CONNECTIONS`, `LLM_HTTP_MAX_KEEPALIVE_CONNECTIONS` | SDK가 지원하는 경우만 매핑, 클라이언트 수에 따른 전체 연결 수 계산 |
| 그래프 | `AGENT_RUN_TIMEOUT_SECONDS`, `AGENT_MAX_STEPS` | 무한 반복·장기 점유 방지 |
| 종료 | `SHUTDOWN_GRACE_SECONDS` | 진행 작업 정리 후 자원 해제까지의 유한한 대기 |
| 지도·검색 | `GOOGLE_MAPS_API_KEY`, `TAVILY_API_KEY`, `RECOMMENDATION_TOOL_TIMEOUT_SECONDS` | 키가 있는 도구를 구성하며 호출 제한은 기본 8초, 최대 30초 |
| 사진 | 제공자별 URL·자격 증명·업로드 한도 | 후속 구현에서 구체화 |

풀 크기·시간·재시도 기본값은 부하·비용·응답 시간 검증 후 정한다. `RECOMMENDATION_MODEL`을 설정할 때는 비어 있지 않은 `GEMINI_API_KEY`가 필요하다. 모델을 설정하지 않은 로컬 기반 모드에서는 추천 실행이 `tool_failed`로 종료된다. 도구 선택 기준은 [추천 프롬프트](../../../src/trip_app/agents/prompts/information.yml)에 둔다.

게이트웨이와 Celery 워커는 별도의 `GatewaySettings`에서 Redis 주소와 전달 제한 시간을 읽는다. 워커는 `API_UPSTREAM_SCHEME`, `API_UPSTREAM_HOST`, `API_UPSTREAM_PORT`로 업무 FastAPI 주소를 조합한다. `API_UPSTREAM_URL`이 설정된 경우 해당 주소가 우선한다. [요청 전달 워커](../../../README.md#요청-전달-워커)

## Supabase DB 설정

DB 제공자는 **Supabase PostgreSQL**로 확정한다. 연결 주소·비밀·연결 방식·스키마·연결 수·대기 시간 등 환경별 조정이 필요한 값은 `core/config.py`의 타입 있는 설정으로 모은다. `core/database.py`가 이 설정으로 엔진·세션 팩토리·체크포인트 연결을 조립하며, 도메인과 repository에 DSN·풀 크기·환경 변수 접근을 하드코딩하지 않는다. 업무 DB와 Alembic에 아래 정책을 구현했다. `CHECKPOINT_*`는 별도 후속 계약이다.

초기에는 무료 플랜에서 사용할 수 있는 **공유 풀러의 session 모드**를 사용하고, 앱의 연결 재사용은 `DB_POOL_MODE=null`로 끄는 안을 기준으로 한다. `session`은 Supabase 연결 방식, `null`은 SQLAlchemy 앱 풀 정책이다. 요청별 `AsyncSession`과도 구분한다. 재사용이 필요하면 검증 후 `queue`로 변경할 수 있다. [연결 방식과 플랜](https://supabase.com/docs/guides/database/connecting-to-postgres)

| 설정명 | 용도·검증 |
| --- | --- |
| `DB_ENABLED` | 업무 API 실행용 `.env.example`은 true. 설정 파일·환경 변수가 없으면 기본 false로 기반 모드를 실행. true와 DATABASE_URL을 함께 설정 |
| `DATABASE_URL` | Supabase Connect 화면에서 확인한 업무 DB 주소·사용자·비밀번호. SQLAlchemy 비동기 드라이버에 맞게 처리하고 비밀값으로 보관 |
| `DB_CONNECTION_MODE` | 초기 `session`, 네트워크가 지원하면 `direct`. 호스트·포트·계정과 모드가 맞는지 검증 |
| `DB_SCHEMA` | 업무 테이블·Alembic 대상 스키마. 식별자를 검증하고 모델·마이그레이션에 같은 값 적용 |
| `DB_SSL_MODE`, `DB_SSL_ROOT_CERT` | 배포 환경의 TLS·서버 인증서/호스트 검증과 CA 경로. 운영은 `verify-full` 기준, 드라이버별 옵션으로 변환 |
| `DB_POOL_MODE` | 초기 `null`은 `NullPool`, 선택 `queue`는 비동기 엔진의 연결 재사용 풀. 지원하지 않는 값은 시작 시 거절 |
| `DB_MAX_CONCURRENT_CONNECTIONS` | 앱 풀 활성 여부와 별개인 worker별 활성 업무 연결 상한. 재사용을 꺼도 무제한 연결을 만들지 않음 |
| `DB_ACQUIRE_TIMEOUT_SECONDS` | 풀 모드와 무관한 활성 연결 슬롯 획득 대기 제한. `null`에서도 포화 시 무한 대기 방지 |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | `queue`일 때만 적용. `DB_MAX_CONCURRENT_CONNECTIONS`·프로젝트 한도와 일치하게 검증 |
| `DB_POOL_TIMEOUT_SECONDS`, `DB_POOL_RECYCLE_SECONDS`, `DB_POOL_PRE_PING` | `queue`일 때 획득 대기·연결 재생성·상태 확인. `null` 모드에서 적용됐다고 표시하지 않음 |
| `DB_CONNECT_TIMEOUT_SECONDS`, `DB_COMMAND_TIMEOUT_SECONDS` | 연결 수립·개별 명령 대기 제한. 재사용 없이 연결을 여는 비용과 함께 검증 |
| `DB_STATEMENT_TIMEOUT_MS`, `DB_LOCK_TIMEOUT_MS` | SQL 실행·잠금 대기 제한. 1~2147483647ms만 허용하고 0 무제한 거절. 각 업무 트랜잭션에서 SET LOCAL로 적용하며, direct 연결에서는 시작 설정으로도 전달 |
| `DB_ECHO` | SQL 디버그 로그. 항상 false; SQL·바인딩·비밀값 노출을 막기 위해 true 거절 |
| `MIGRATION_DATABASE_URL`, `MIGRATION_DB_CONNECTION_MODE` | Alembic·DDL 전용 접속과 권한. 직접 연결 우선, 필요한 경우 검증한 session 연결 사용. 요청 처리 계정과 역할 구분 |
| `MIGRATION_DB_SSL_MODE`, `MIGRATION_DB_SSL_ROOT_CERT` | 마이그레이션 드라이버의 TLS·CA 설정. 운영 접속의 인증서 검증 유지 |
| `MIGRATION_DB_CONNECT_TIMEOUT_SECONDS`, `MIGRATION_DB_STATEMENT_TIMEOUT_MS`, `MIGRATION_DB_LOCK_TIMEOUT_MS` | DDL 연결·SQL 실행·잠금 대기 제한. Session pooler에는 SQL 실행·잠금 대기 제한을 연결 직후 SQL로 적용 |
| `CHECKPOINT_DATABASE_URL`, `CHECKPOINT_DB_CONNECTION_MODE`, `CHECKPOINT_DB_SCHEMA` | psycopg용 체크포인트 연결과 전용 스키마. 초기 `session`, 업무 세션·DDL 대상과 구분 |
| `CHECKPOINT_DB_SSL_MODE`, `CHECKPOINT_DB_SSL_ROOT_CERT` | 체크포인트 연결의 TLS 정책. 업무용 설정과 같은 환경 정책을 일관되게 적용 |
| `CHECKPOINT_DB_POOL_ENABLED` | 초기 `false`. 실행 범위의 비동기 연결을 사용·종료하며, 필요 시 별도 psycopg 풀 사용을 선택 |
| `CHECKPOINT_DB_MAX_CONCURRENT_CONNECTIONS` | 체크포인트용 worker별 활성 연결 상한. 풀 비활성 시에도 적용 |
| `CHECKPOINT_DB_ACQUIRE_TIMEOUT_SECONDS` | 체크포인트 활성 연결 슬롯 획득 대기 제한. 실행·풀 획득 예산 안에서 적용 |
| `CHECKPOINT_DB_CONNECT_TIMEOUT_SECONDS`, `CHECKPOINT_DB_STATEMENT_TIMEOUT_MS`, `CHECKPOINT_DB_LOCK_TIMEOUT_MS` | psycopg 연결 수립·체크포인트 SQL·잠금 대기 제한. 업무용 설정과 구분해 명시적으로 주입 |
| `CHECKPOINT_DB_POOL_MIN_SIZE`, `CHECKPOINT_DB_POOL_MAX_SIZE`, `CHECKPOINT_DB_POOL_TIMEOUT_SECONDS` | 체크포인트 풀을 켰을 때만 생성 수·상한·대기를 제어 |

`DATABASE_URL`은 SQLAlchemy·asyncpg용, `CHECKPOINT_DATABASE_URL`은 psycopg용으로 검증·변환한다. 마이그레이션 URL도 선택한 드라이버에 맞춰 처리한다. 같은 URL 문자열과 TLS query를 모든 드라이버에 그대로 넘기지 않는다. 초기에는 transaction 모드를 활성화하지 않으며, prepared statement·세션 상태·체크포인터 호환 검증 전에는 해당 모드 설정을 거절한다. 상세는 [DB 연결과 세션](./database.md)을 따른다.

Supabase Dashboard의 서버 측 풀 크기·프로젝트 연결 한도·요금제·네트워크 설정은 운영 설정이다. 앱의 `DB_POOL_SIZE`를 바꿨다고 해당 값이 변경되지는 않는다. Dashboard의 실제 한도와 worker·체크포인트·관리 작업의 연결 예산을 맞춘다. [연결 풀과 한도](https://supabase.com/docs/guides/database/connecting-to-postgres/pooling-and-limits)

## 로딩과 사용

앱 시작 시 환경 변수와 검증한 배포 비밀을 읽고 설정 오류는 요청 수락 전에 드러내도록 한다. 개발용 `.env`를 지원한다면 실제 비밀 파일은 Git에서 제외하고 비밀값 없는 예시만 문서화한다. 설정 객체는 `main.py`가 [클라이언트 풀](./client.md)과 DB 자원을 생성할 때 전달한다. 서비스가 호출마다 환경 변수를 읽거나 설정을 수정하지 않는다.

필수 자원의 준비 실패는 시작 실패로 처리하고, 선택 자원의 부분 운영은 명시적인 정책이 있을 때만 허용한다. 키·URL에 포함된 자격 증명·전체 설정 덤프를 로그나 오류 응답에 노출하지 않는다. 키 교체와 모델 변경은 풀 재생성 또는 재시작 정책으로 처리한다.

DB 스키마는 마이그레이션에서 준비하고 런타임 계정에는 필요한 권한만 부여한다. Supabase DB 비밀번호와 프로젝트 API 키는 별개이며, SQL 연결만 사용하는 구성에서는 `SUPABASE_URL`·API 키·관리 키를 필수값으로 요구하지 않는다. Auth·Storage·Realtime 도입은 별도 결정이다.

## 검증 기준

필수값 누락, 잘못된 형식, 음수·0 한도, 지원하지 않는 제공자 조합, 잘못된 연결 한도, 테스트별 설정 격리와 비밀값 마스킹을 확인한다. 실제 도입 시 [FastAPI 설정 안내](https://fastapi.tiangolo.com/advanced/settings/)와 제공자 SDK의 지원 옵션을 확인한다.

DB는 session/direct URL·드라이버·TLS·스키마 정합성, 앱 풀 on/off와 연결 상한, 사용하지 않는 풀 옵션 처리, 마이그레이션·체크포인트 분리, 설정 오류 시 시작 실패를 검증한다. 조정값의 구체적인 숫자와 비밀은 운영 환경을 확인한 뒤 주입하며 문서에 실제 값을 넣지 않는다.

현재 URL은 SecretStr로 보관하고 PostgreSQL URL만 asyncpg용으로 정규화한다. TLS query 등 모든 URL query를 거절한다. 관리·public 스키마와 transaction 모드·6543 포트를 거절하며 알려진 Supabase endpoint의 모드·계정·포트를 교차 검증한다. 일반 호스트의 서버 모드는 운영자가 확인한다. 운영의 업무·DDL 연결은 verify-full만 허용한다. queue의 크기+overflow는 활성 상한 이하이며 null에서는 재사용 옵션을 엔진에 전달하지 않는다. 실제 Supabase 자격 증명·프로젝트 한도는 아직 제공되지 않았다.

## 게스트·모임 설정

`GUEST_SESSION_TTL_SECONDS=2592000`, `INVITE_TTL_SECONDS=86400`은 각각 게스트 세션·초대의 수명이다. `GPS_MAX_AGE_SECONDS=60`, `GPS_MAX_ACCURACY_METERS=50`, `GPS_MAX_FUTURE_SECONDS=10`으로 위치의 최신성·정확도·미래 오차를 검증한다. 전부 유한 양수로 검증하며 수치는 운영·현장 검증 전 개발 기본값이다. 토큰과 초대 원문을 설정 덤프·로그에 기록하지 않는다. 계정 복구와 소유권 이전·모임 종료는 별도 구현 대상이다.
