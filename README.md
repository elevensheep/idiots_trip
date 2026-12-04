# 여행 놀이 어시스턴트 백엔드

Python 3.12 이상과 FastAPI를 사용하는 서버 기반이다. 앱 생성·비동기 lifespan·설정·structlog JSON 로그·버전별 라우터·의존성 주입·비동기 LLM 풀·SQLAlchemy 비동기 DB 기반과 Alembic 환경을 구현했다. 기존 `src/trip_app` 구조를 유지한다.

## 설치와 실행

업무 API는 로컬에서 서버를 실행할 때도 **Supabase PostgreSQL**을 사용한다. 저장소 루트에서 [uv](https://docs.astral.sh/uv/)로 의존성을 설치하고 설정 파일을 준비한다.

```bash
uv sync --locked
cp -n .env.example .env
```

1. Supabase 대시보드의 **Connect → Session pooler**에서 SQL 연결 정보를 확인한다. `.env`에 `DB_ENABLED=true`와 업무 계정의 `DATABASE_URL`을 설정한다. 기본 연결 설정은 포트 5432, `DB_CONNECTION_MODE=session`, `DB_SSL_MODE=verify-full`, `DB_POOL_MODE=null`이다. [Supabase 연결 안내](https://supabase.com/docs/guides/database/connecting-to-postgres#shared-pooler-session-mode)
2. 처음 연결하는 프로젝트에는 업무 스키마와 역할을 준비하고 별도 DDL 접속으로 [마이그레이션](#마이그레이션)을 적용한다.
3. [요청 전달 워커](#요청-전달-워커)에 따라 Redis 7.2, 업무 FastAPI, Celery 워커, 앱 게이트웨이를 실행한다.

앱의 로컬 API 주소는 게이트웨이의 `http://127.0.0.1:8000`이다. 업무 FastAPI는 워커가 접근할 수 있는 주소에 둔다. PostgreSQL 16 컨테이너는 로컬·CI 통합 테스트에서만 사용한다.

- 생존 확인: `GET http://127.0.0.1:8000/api/v1/health/live` → `{"status":"ok"}`
- 앱 자원 준비 확인: `GET http://127.0.0.1:8000/api/v1/health/ready` → `{"status":"ready","llm":"unconfigured","database":"connected"}` (추천 모델 미설정 예시)
- 업무 API OpenAPI는 `http://127.0.0.1:8001/openapi.json`, Swagger UI는 `http://127.0.0.1:8001/docs`에서 확인한다. 앱에서 사용하는 계약은 [OpenAPI 파일](contracts/openapi.json)과 같다.

`ready`는 LLM 풀 상태와 활성 DB의 실제 `SELECT 1` 성공을 확인한다. `database=unconfigured`는 명시적인 DB 없는 기반 모드이고, `connected`는 이번 검사에서 연결에 성공했다는 뜻이다. DB를 켰다면 시작 시 필수 연결 확인에 실패할 경우 앱이 시작되지 않는다. 실행 중 DB 장애·획득 timeout은 readiness 오류로 반영한다. `llm=configured`는 모델 설정 또는 factory 주입이 완료됐다는 의미다. 추천 모델과 도구의 실호출 여부는 준비 상태 응답에 포함하지 않는다.

`--no-access-log`는 Uvicorn 기본 접근 로그의 원시 URL·query 기록을 끈다. 앱의 JSON 접근 로그는 라우트 템플릿·메서드·상태·처리 시간·서버 생성 요청 ID만 기록한다. Uvicorn 자체 시작·종료 로그는 별도 형식이다.

## 환경 설정

환경 변수 또는 선택적인 루트 `.env`를 읽는다. 필요하면 `.env.example`을 `.env`로 복사한다. 실제 비밀 파일은 Git에서 제외한다. 설정 우선순위는 명시적인 `Settings(...)` 인자, 환경 변수, `.env`, 기본값 순서다. 설정은 lifespan 시작 시 검증하며 import 시 연결하지 않는다.

| 변수 | 로컬 기본값 | 검증·의미 |
| --- | --- | --- |
| `APP_ENV` | `development` | `development`, `test`, `production` |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `LLM_POOL_SIZE` | `2` | worker별 동시 대여 슬롯 수, 양의 정수 |
| `LLM_MAX_WAITERS` | `8` | 슬롯 대기자 수, 0이면 즉시 포화 오류 |
| `LLM_ACQUIRE_TIMEOUT_SECONDS` | `5` | 슬롯 획득 제한, 유한 양수 |
| `LLM_CALL_TIMEOUT_SECONDS` | `30` | 한 호출·스트림 소비 전체의 제한, 유한 양수 |
| `SHUTDOWN_GRACE_SECONDS` | `5` | 종료 정리 단계의 유한 대기, 유한 양수 |

수치는 실행 가능한 로컬 초기값이며 운영 부하·제공자 예산 검증값이 아니다. 추천 모델·도구와 DB 설정은 아래에서 설명한다. LLM 클라이언트는 factory로도 주입할 수 있다.

## 코드와 외부 연동 상태

- `main.py`: `create_app(settings=None, llm_client_factory=None)`와 기본 `app`. FastAPI lifespan에서 환경 설정을 읽고 Supabase DB 엔진과 LLM 클라이언트 풀을 앱 인스턴스마다 준비한다. DB 연결 확인 후 설정과 공용 자원을 `app.state.resources`에 게시하며, 앱 종료나 시작 실패 시 준비한 자원을 닫는다. DB 세션은 의존성 주입을 통해 요청마다 열고 닫는다.
- `gateway.py`와 `tasks/http.py`는 앱의 HTTP 요청을 큐에 넣고 워커에서 업무 FastAPI로 전달한다.
- `api/router.py` → `api/v1/router.py` → `<domain>/routers.py`: `/api/v1` 라우팅. 상태 확인은 `health/routers.py`에서 서비스로 전달한다. users·meetings는 게스트 인증·모임 참여 API를 제공하며 나머지 업무 도메인의 router는 확장 지점이다.
- `dependencies`: 앱 자원·설정·LLM 풀·서비스 주입. HTTP와 WebSocket에 사용할 수 있는 `HTTPConnection`으로 자원을 찾는다. 테스트에서는 `dependency_overrides`를 사용할 수 있다.
- `core`: 불변 설정·JSON 로깅·공급자 중립 LLM 계약과 풀. 요청별 입력을 공유 클라이언트에 저장하지 않는다.

추천 모델은 Gemini Developer API의 모델 이름과 API 키로 구성한다. 모델을 설정하지 않은 로컬 실행에는 `UnconfiguredLLMClient`를 사용한다. 게스트 인증·서버 GPS 검증·모임 참여, LangGraph 추천, Google Maps MCP·Tavily 어댑터, 후보 점수 게임과 게임·결정 타임라인을 구현했다. 실제 Supabase 연결, 제공자 실호출, 모바일 GPS, 사진, WebSocket은 후속 단계다.

## 요청 전달 워커

앱 → HTTP 게이트웨이 → Redis 작업 큐 → Celery 워커 → 업무 FastAPI 순서로 요청을 전달한다. 게이트웨이는 `/api/v1/` 요청을 `trip_app.api.request` 작업으로 등록한다. 워커는 설정된 FastAPI 주소에 같은 메서드·경로·쿼리·본문과 인증·멱등성 헤더를 보내고, 게이트웨이는 응답 상태와 본문을 앱에 돌려준다. 업무 FastAPI가 모임·게임·타임라인을 처리하고 추천 과정에서 Gemini Developer API·Google Maps MCP·Tavily를 호출한다.

로컬에서는 각 명령을 별도 터미널에서 실행한다. [Redis 7.2 공식 이미지](https://hub.docker.com/_/redis/tags?name=7.2-alpine)

```bash
docker run --rm --name trip-app-redis -p 127.0.0.1:6379:6379 redis:7.2-alpine
```

```bash
uv run --locked uvicorn trip_app.main:app --host 127.0.0.1 --port 8001 --no-access-log
```

```bash
uv run --locked celery -A trip_app.tasks.worker:app worker --loglevel=WARNING
```

```bash
uv run --locked trip-app
```

게이트웨이와 워커는 동일한 Redis 주소와 전달 시간 설정을 사용한다. DB와 추천 제공자 설정은 업무 FastAPI에서 읽는다. 작업 메시지에는 앱 인증 헤더와 요청 본문이 포함되므로 Redis는 게이트웨이와 워커가 접근하는 비공개 주소에 둔다. 응답은 조회 후 삭제하고 Redis 결과 키에는 60초 만료를 적용한다. 앱 응답 제한 시간에는 큐 대기가 포함되며, 시간 초과 응답을 받은 요청이 FastAPI에서 이미 실행 중일 수 있다. [Celery Redis 설정](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/redis.html)

| 변수 | 로컬 기본값 |
| --- | --- |
| `CELERY_BROKER_URL` | `redis://127.0.0.1:6379/0` |
| `CELERY_RESULT_BACKEND` | `redis://127.0.0.1:6379/1` |
| `API_UPSTREAM_SCHEME` | `http` |
| `API_UPSTREAM_HOST` | `127.0.0.1` |
| `API_UPSTREAM_PORT` | `8001` |
| `API_UPSTREAM_URL` | 미설정. 지정하면 위 세 값에 우선 |
| `API_FORWARD_TIMEOUT_SECONDS` | `45` |

워커는 시작할 때 이 설정을 읽고 모든 업무 API 요청에 같은 대상 주소를 사용한다. 예를 들어 업무 FastAPI가 컨테이너 서비스 `backend`의 포트 8001에서 실행된다면 워커에 `API_UPSTREAM_HOST=backend`와 `API_UPSTREAM_PORT=8001`을 지정한다. Redis에 TLS를 사용하면 주소에 `rediss://`를 지정한다. 로컬 통합 검사는 `TEST_REDIS_URL=redis://127.0.0.1:6379/0 uv run --locked pytest -q tests/integration/test_redis.py`로 실행한다.

## LLM 어댑터 교체

`core/client.py`의 `AsyncLLMClient` 계약을 구현하는 비동기 factory를 `create_app(llm_client_factory=...)`에 전달한다. factory는 슬롯마다 독립된 클라이언트를 반환해야 한다. `generate(request)`는 `LLMResponse`, `stream(request)`는 닫을 수 있는 비동기 iterator, `aclose()`는 비동기 정리를 제공한다. 동기 SDK를 직접 호출하거나 취소를 무시하는 어댑터는 지원 계약에 맞지 않는다.

추천용 어댑터는 `LLMRequest.tools`로 받은 도구를 모델에 바인딩하고, 모델이 선택한 도구 이름과 인자를 `LLMResponse.tool_calls`에 담아 반환한다. 도구 실행은 추천 그래프가 담당한다.

```python
from trip_app.core.client import LLMMessage, LLMRequest

# lifespan이 소유한 풀을 dependencies에서 주입받은 서비스/노드 안에서 사용한다.
request = LLMRequest(messages=(LLMMessage(role="user", content="요청 내용"),))
async with llm_pool.acquire() as lease:
    response = await lease.generate(request)

# 중간 break·예외·취소에도 스트림을 명시적으로 닫는다.
async with llm_pool.acquire() as lease:
    async with lease.stream(request) as chunks:
        async for chunk in chunks:
            consume(chunk)
```

교체하는 어댑터는 해당 SDK의 생성·인증·모델 호출을 구현한다. 재시도는 자동 수행하지 않으며, 필요하면 슬롯을 반환한 뒤 전체 실행 예산 안에서 상위 계층이 제한적으로 수행한다. 풀은 worker마다 독립되므로 전체 동시 사용 상한은 worker 수에 비례한다. 상세한 실패·종료 정책은 [LLM 풀 문서](docs/app/core/client.md)를 따른다.

풀 오류가 HTTP 응답으로 전파되면 `{"error":{"code":"...","message":"...","request_id":"..."}}` 형식을 사용한다. 포화·종료·미연결은 503, 획득·호출 시간 초과는 504로 변환한다. 추천 실행 중 발생한 모델 오류는 추천 상태 `tool_failed`로 반환한다. 스트림 응답을 이미 시작했다면 HTTP 상태 변경은 불가능하므로 향후 스트리밍 API에서 별도 이벤트 계약이 필요하다.

## 검증

저장된 [OpenAPI 계약](contracts/openapi.json)과 런타임 스키마를 비교한다. 계약 변경 시 `uv run --locked python scripts/export_openapi.py`로 갱신한다. [앱 연결 전 백엔드 검증 안내](docs/guides/backend-validation.md)에서 PostgreSQL CI와 재접속 검증 절차를 확인할 수 있다.

```bash
uv run --locked pytest -q -rs
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked python scripts/export_openapi.py --check
uv build
```

기본 테스트는 외부 서비스·실제 키·DB 없이 실행하며 PostgreSQL 통합 테스트는 이유를 표시하고 skip한다. 설정 검증·로그 민감값 배제·동시 요청 ID 격리, 앱별 lifespan/주입/부분 초기화 정리, 풀 동시성·대기 제한·시간 초과·실패·취소·스트림 종료·앱 종료를 검증한다. 외부 SDK와 실제 서비스의 연결·응답 품질·취소 지원을 검증한 결과는 아니다.

## 업무 DB 연결과 세션

`.env.example`은 업무 API 실행용이므로 `DB_ENABLED=true`를 설정한다. `DATABASE_URL`을 함께 제공해야 서버가 시작된다. 설정 파일과 DB 환경 변수를 생략한 서버는 `DB_ENABLED=false`로 시작하며 health·LLM 기반만 실행할 수 있다. 이 모드에서 DB 의존성을 사용하는 기능은 `503 database_not_configured`를 반환한다.

실제 주소·계정·비밀번호는 Supabase Connect 화면과 배포 비밀에서 받는다. 초기 `DB_CONNECTION_MODE=session`, `DB_POOL_MODE=null`은 공유 풀러의 session 접속과 SQLAlchemy `NullPool`을 뜻한다. direct URL이면 모드도 `direct`로 바꾼다. `postgres://`, `postgresql://`, `postgresql+asyncpg://`를 받아 asyncpg로 정규화한다. URL query는 거절하며 TLS·timeout은 별도 설정을 사용한다. 비밀번호 특수문자는 URL 인코딩한다. 알려진 Supabase endpoint의 모드·포트·계정을 교차 검증하고 transaction 모드와 6543 포트를 거절한다. 일반 호스트의 서버 측 실제 모드는 배포 담당자가 확인해야 한다.

| 변수 | 로컬 초기값 | 적용 기준 |
| --- | --- | --- |
| `DB_ENABLED`, `DATABASE_URL` | `false`, 미설정 | 명시적인 업무 DB 활성화·비밀 접속 URL |
| `DB_CONNECTION_MODE`, `DB_SCHEMA` | `session`, `trip_app` | session/direct; 전용 소문자 스키마, 관리 스키마·public 금지 |
| `DB_SSL_MODE`, `DB_SSL_ROOT_CERT` | `verify-full`, 미설정 | disable/require/verify-ca/verify-full; 선택 CA 파일, 운영은 verify-full 필수 |
| `DB_POOL_MODE` | `null` | null/queue, 초기 재사용 비활성 |
| `DB_MAX_CONCURRENT_CONNECTIONS` | `4` | worker별 연결 수립·checkout부터 반환·종료까지의 상한 |
| `DB_ACQUIRE_TIMEOUT_SECONDS` | `5` | 풀 모드와 무관한 연결 사용권 대기 제한 |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | `2`, `0` | queue에서만 적용; 크기는 양수, overflow 0 이상, 합은 활성 상한 이하 |
| `DB_POOL_TIMEOUT_SECONDS` | `5` | queue의 별도 재사용 연결 대기 제한 |
| `DB_POOL_RECYCLE_SECONDS`, `DB_POOL_PRE_PING` | `300`, `true` | queue의 연결 재생성·상태 확인 |
| `DB_CONNECT_TIMEOUT_SECONDS`, `DB_COMMAND_TIMEOUT_SECONDS` | `10`, `30` | 연결 수립·개별 asyncpg 명령 예산 |
| `DB_STATEMENT_TIMEOUT_MS`, `DB_LOCK_TIMEOUT_MS` | `30000`, `5000` | 서버 SQL·잠금 timeout, 1~2147483647ms; 0 무제한 금지 |
| `DB_ECHO` | `false` | SQL·값 노출을 막기 위해 true 거절 |
| `MIGRATION_DATABASE_URL` | 미설정 | DDL 계정 전용, 업무 URL로 대체하지 않음 |
| `MIGRATION_DB_CONNECTION_MODE` | `direct` | direct 우선, 검증한 session도 가능 |
| `MIGRATION_DB_SSL_MODE`, `MIGRATION_DB_SSL_ROOT_CERT` | `verify-full`, 미설정 | 별도 TLS·CA, 운영 verify-full 필수 |
| `MIGRATION_DB_CONNECT_TIMEOUT_SECONDS` | `10` | 별도 DDL 연결 시간 제한 |
| `MIGRATION_DB_STATEMENT_TIMEOUT_MS`, `MIGRATION_DB_LOCK_TIMEOUT_MS` | `120000`, `10000` | 요청용 제한과 분리한 DDL 예산 |

숫자는 유한 양수이며 overflow만 0을 허용한다. `null`에서도 미사용 queue 옵션의 형식은 검증하지만 엔진에는 적용하지 않는다. queue는 재사용을 위해 유휴 물리 연결을 유지하므로 Supabase session 연결 예산에 포함한다. 전체 예산은 worker 수 × 업무 연결 상한에 향후 체크포인트·관리 작업의 여유를 더해 프로젝트 한도와 맞춘다. 공유 풀러 설정·ORM 세션·앱 DB 풀·LLM 풀은 서로 다르다.

`dependencies/db.py`의 `get_db_session`은 요청마다 세션을 제공한다. 독립 task·응답 후 작업은 `get_database`로 받은 자원에서 `async with database.session() as session:`을 각각 실행한다. 같은 세션을 다른 task로 넘기면 사용을 거절한다. 세션은 lazy하게 연결을 획득하고 commit/rollback 뒤 연결을 반환하므로 열린 세션 객체 자체가 연결 슬롯을 계속 점유하지 않는다. 종료 시 미완료 트랜잭션을 정리하며 자동 commit은 하지 않는다. commit/rollback은 서비스에서 업무 단위로 명시한다. 서비스가 무결성 예외를 처리하려면 자신의 트랜잭션 범위 안에서 처리한다. LLM·지도 등 외부 응답을 기다리는 동안 트랜잭션을 유지하지 않는다.

DB 자원은 lifespan 소유이며 새 세션 차단·진행 세션 정리·엔진 종료 순서로 닫는다. 종료 유예 이후 남은 작업은 취소하고 세션 정리·연결 종료에도 유한한 대기 제한을 적용한다. queue 종료 중 한 연결의 제한이 끝나도 남은 유휴 연결 정리를 계속한다. asyncpg의 비동기 취소·종료 계약을 사용하며 세션 정리는 반복 취소에도 완료한다. 사용권은 SQLAlchemy 2.0 풀의 획득·반환 경계에서 적용하며 잠금 버전과 회귀 테스트로 호환성을 검증한다. DB 오류는 기존 `error.code/message/request_id` 형식으로 반환한다. 미설정·종료·접속 실패는 503, 획득·명령 시간 초과는 504다. DSN·비밀번호·SQL·바인딩·드라이버 오류 원문은 응답과 전용 엔진 로그에 남기지 않는다.

## 마이그레이션

공통 모델은 `core/models.py`의 `Base`와 제약 이름 규칙을 사용한다. 런타임의 논리 스키마 `app`은 `DB_SCHEMA`로 번역하고 Alembic도 같은 실제 스키마로 비교한다. 배포 관리자가 전용 스키마와 런타임·DDL 계정 최소 권한을 먼저 준비해야 한다. 게스트 사용자·세션·모임·참여·초대·최소 여행 모델과 초기 revision이 있으며 앱 시작 시 `create_all`·마이그레이션·업무 테이블 생성을 실행하지 않는다.

별도 `MIGRATION_DATABASE_URL`·TLS 설정을 비밀 환경으로 주입한 뒤 저장소 루트에서 실행한다. `uv build`의 소스 배포본에도 Alembic 환경·설정 예시·문서·잠금 파일을 포함한다. wheel은 앱 패키지이므로 마이그레이션 작업에는 저장소 또는 소스 배포본을 별도로 사용한다.

```bash
uv run --locked alembic history
uv run --locked alembic current
uv run --locked alembic revision --autogenerate -m "변경 설명"
uv run --locked alembic upgrade head --sql
# 생성 SQL과 접속 대상·계정·DB_SCHEMA를 검토한 뒤 명시적으로 적용
uv run --locked alembic upgrade head
uv run --locked alembic check
```

`current`·`check`·자동 생성도 DB 접속이 필요하다. `upgrade`는 DDL을 적용하므로 배포 단계에서만 명시적으로 실행한다. 자동 생성은 등록된 업무 테이블만 비교하며 미등록 기존 테이블이나 Supabase 관리 스키마를 삭제 대상으로 만들지 않는다. 도메인 모델을 추가하면 `migrations/support.py`에 명시적으로 import하고 revision의 스키마와 권한 영향을 검토한다. 테이블 제거는 명시적 revision으로 작성한다. 스키마 변경은 데이터 이관을 대신하지 않는다. 자세한 절차는 [마이그레이션 안내](migrations/README.md)를 따른다.

## 로컬 PostgreSQL 통합 검증

테스트 더블로는 실제 SQL·격리·트랜잭션을 검증하지 않는다. PostgreSQL 테스트는 `TEST_POSTGRES_URL`과 `TEST_POSTGRES_ALLOW_DDL=1`을 모두 지정할 때만 실행하며 loopback 주소만 허용한다. 실행마다 무작위 전용 스키마·probe 테이블을 만들고 정리한다. **기존 업무 DB나 Supabase 자격 증명을 이 테스트에 사용하지 않는다.** 아래는 폐기 가능한 로컬 테스트 DB 예시이며 Supabase 주소·자격 증명이 아니다.

```bash
docker run --detach --rm --name trip-app-postgres-test \
  --publish 127.0.0.1:55432:5432 \
  --env POSTGRES_HOST_AUTH_METHOD=trust --env POSTGRES_DB=trip_app_test postgres:16-alpine
docker exec trip-app-postgres-test pg_isready -U postgres -d trip_app_test
TEST_POSTGRES_URL=postgresql://postgres@127.0.0.1:55432/trip_app_test \
TEST_POSTGRES_ALLOW_DDL=1 uv run --locked pytest tests/integration -q -rs
docker stop trip-app-postgres-test
```

컨테이너가 준비된 뒤 테스트를 실행한다. 로컬 전용 trust는 테스트 컨테이너에만 사용한다. 실제 PostgreSQL에서 null/queue 모드별 세션 격리·commit/rollback·미완료 정리·취소·연결 상한·획득 및 명령 timeout·마이그레이션 범위를 검증한다. 환경변수가 없으면 `pytest -rs`에 실제 PostgreSQL 미실행 사유가 표시된다. SQLite로 대체하지 않는다. 이 검증은 실제 Supabase session 풀러·TLS·역할·프로젝트 한도를 검증한 결과가 아니다.

기획과 구현 경계는 [문서 목록](docs/README.md), [백엔드 구조](docs/app/README.md), [기술 스택](docs/planning/tech-stack.md)을 참고한다.

## 게스트 인증과 모임 참여

실제 DB를 활성화하고 전용 업무 스키마·권한을 준비한 뒤 `uv run --locked alembic upgrade head`로 초기 업무 revision을 적용한다. 앱 시작 시 자동 적용하지 않는다. `POST /api/v1/users/sessions`에 `{display_name}`을 보내 발급받은 access_token을 `Authorization: Bearer ...` 헤더로 사용한다. 토큰은 발급 때만 반환되며 DB에는 해시만 보관한다.

모임 생성은 UUID `Idempotency-Key`와 `{purpose,location}`을 받는다. location은 latitude·longitude·accuracy_meters·시간대가 있는 measured_at이다. 생성자만 초대 발급·폐기와 목적·조건 변경을 할 수 있다. 참여자는 초대 토큰과 유효 GPS로 참여하고 본인 위치 갱신·탈퇴를 한다. 모임 생성은 초기 여행과 같은 트랜잭션이며 빈 타임라인 사건을 임의 생성하지 않는다. [전체 API 계약](docs/app/api/endpoint.md#구현된-게스트모임-계약)을 따른다.

| 환경 변수 | 개발 기본값 | 의미 |
| --- | --- | --- |
| GUEST_SESSION_TTL_SECONDS | 2592000 | 게스트 세션 30일 |
| INVITE_TTL_SECONDS | 86400 | 초대 24시간 |
| GPS_MAX_AGE_SECONDS | 60 | 측정 후 허용 시간 |
| GPS_MAX_ACCURACY_METERS | 50 | 허용 정확도(m) |
| GPS_MAX_FUTURE_SECONDS | 10 | 미래 측정 시각 허용 오차 |

수치는 설정 가능한 개발 초기값이며 실제 기기·운영 검증값이 아니다. 기준 위치는 생성 당시 생성자 GPS로 고정한다. 목적 변경은 expected_version을 요구하고 충돌은 409다. 생성자 탈퇴는 현재 409이며 소유권 이전·모임 종료는 후속 범위다. 게스트 세션 상실·만료 후 복구와 계정 연결은 아직 없으므로 여행 후 접근을 완성한 것으로 표시하지 않는다. 세션 만료·폐기·탈퇴로 여행 데이터를 자동 삭제하지 않는다.

`tests/integration/test_participation.py`는 기존 TEST_POSTGRES_URL·TEST_POSTGRES_ALLOW_DDL=1 opt-in을 사용한다. 격리된 실제 PostgreSQL에 무작위 스키마를 만들고 Alembic 적용·되돌리기·재적용, 실제 HTTP 인증·모임 원자성·중복 요청·권한·GPS·초대·탈퇴를 검증한다. loopback 주소만 허용하고 실제 Supabase에 DDL을 적용하지 않는다.

목적·조건 PATCH는 생략한 필드를 유지하고 constraints/custom_purpose의 명시적 null은 값을 지운다. purpose=null은 거절하며 기존 값과 합친 최종 목적을 검증한다. expected_version만 보낸 빈 변경은 버전을 증가시키지 않는다. 직접 입력 목적에는 1~100자의 custom_purpose가 필요하다.

## 추천·최종 결정·타임라인

먼저 전용 마이그레이션 환경 변수로 `uv run --locked alembic upgrade head --sql`을 검토하고, 해당 업무 스키마에 `uv run --locked alembic upgrade head`를 적용한다. 최신 revision `0003_game_rounds`는 게임 라운드·제출과 타임라인·결정의 원본 참조를 추가한다.

| 환경 변수 | 기본값 | 용도 |
| --- | --- | --- |
| `RECOMMENDATION_MODEL` | 미설정 | 함수 호출을 지원하는 Gemini 모델 이름 |
| `GEMINI_API_KEY` | 미설정 | Gemini Developer API의 서버 자격 증명 |
| `TAVILY_API_KEY` | 미설정 | 서버의 웹 검색 자격 증명 |
| `GOOGLE_MAPS_API_KEY` | 미설정 | 서버의 Google Maps MCP 자격 증명 |
| `RECOMMENDATION_TOOL_TIMEOUT_SECONDS` | `8` | 모델 도구 선택 단계와 각 조회 도구의 호출 제한. 0초 초과, 최대 30초 |

업무 FastAPI의 환경에 `RECOMMENDATION_MODEL`, `GEMINI_API_KEY`와 사용할 도구의 키를 설정한다. 모델 이름은 함수 호출을 지원하는 Gemini 모델을 직접 지정한다. [Gemini 모델 목록](https://ai.google.dev/gemini-api/docs/models) · [Gemini API 키 안내](https://ai.google.dev/gemini-api/docs/api-key)

모델은 `bind_tools()`로 등록된 `search_maps`·`search_web` 중 필요한 도구를 선택한다. 모델에는 모임의 목적과 입력 제약을 전달하고, 좌표는 서버가 도구 실행 시 적용한다. 도구 선택 기준은 [추천 프롬프트](src/trip_app/agents/prompts/information.yml)에서 수정한다.

1. 현재 GPS가 유효한 모임 참여자가 `POST /api/v1/meetings/{meeting_id}/recommendations`에 새 UUID `Idempotency-Key`를 보낸다. 모임의 현재 목적·제약과 생성 시 고정한 기준 위치를 사용한다.
2. `GET /api/v1/meetings/{meeting_id}/recommendations/{run_id}`로 저장된 결과를 조회한다. 같은 요청 키는 같은 실행을 반환한다. `insufficient_candidates`는 저장할 후보가 부족한 상태이며 `tool_failed`는 모델 미설정·실패, 도구 실패, 실행 만료 등에 사용한다. 모임 버전이나 요청자의 GPS 유효성이 바뀌면 완료 시 `stale`을 반환한다.
3. 모임 생성자가 `POST /api/v1/meetings/{meeting_id}/decisions`에 `{run_id, candidate_id}`를 보내 선택을 확정한다. 같은 선택의 재전송은 동일한 결정 ID를 반환한다.
4. 활성 참여자는 `GET /api/v1/trips/{trip_id}/timeline`에서 확정 당시 출처와 시각이 포함된 결정 기록을 최신순으로 조회한다. 여러 페이지는 `next_cursor`를 `cursor`로 전달한다.

후보는 원문 링크가 있는 웹 검색 페이지다. 위치·영업·가격·제약 충족 여부는 선택 전에 원문에서 확인한다. Maps 미리보기는 첫 실행 응답에만 포함한다. 사용 화면이 생기면 미리보기 바로 뒤에 원본 링크와 Google Maps 출처를 표시한다. 검색에는 기준 좌표를 소수점 두 자리로 줄여 보내고, Maps에는 기준 좌표를 전달한다. 목적과 입력 제약은 각 도구의 질의에 사용한다. [Google Maps 이용 조건](https://cloud.google.com/maps-platform/terms/maps-service-terms)

추천을 받은 모임 생성자가 라운드를 열면 각 참여자가 본인 점수나 불참을 제출한다. 서버는 마지막 입력을 처리하면서 결과와 게임 타임라인을 함께 저장하고, 복불복 그래프는 저장된 스냅샷에서 승자나 동점 후보를 반환한다. [게임 API](docs/app/games/games.md#현재-서버-계약) · [백엔드 검증 가이드](docs/guides/backend-validation.md)
