# 앱 연결 전 백엔드 검증

모바일 앱을 만들기 전에 기존 HTTP 계약과 서버 재시작 후의 모임 복구를 검증한다. 현재 Android·iOS 앱과 실제 기기 GPS 검증은 구현·수행하지 않았다. 서로 다른 API 클라이언트의 토큰·요청 상태를 분리한 테스트는 여러 기기의 서버 동작을 검증하지만 기기 권한·센서·모바일 네트워크 동작을 대신하지 않는다.

## 준비 상태와 실행 모드

설치·서버 실행·환경 변수는 [루트 README](../../README.md), DB·DDL은 [DB 설계](../app/core/database.md)와 [마이그레이션 안내](../../migrations/README.md)를 따른다.

| 확인 | 의미 |
| --- | --- |
| `GET /api/v1/health/live` | ASGI 앱이 응답하는지 확인한다. DB·외부 서비스 연결 성공을 보장하지 않는다. |
| `GET /api/v1/health/ready`, `database=unconfigured` | `DB_ENABLED=false`의 명시적인 DB 없는 기반 모드다. 업무 API는 DB 미설정 오류를 반환한다. |
| `GET /api/v1/health/ready`, `database=connected` | 해당 readiness 요청에서 실제 DB SELECT가 성공했다. 업무 스키마·모든 권한·Supabase 서비스 전체의 검증을 뜻하지 않는다. |
| `llm=unconfigured/configured` | LLM factory 주입 상태다. 실제 외부 모델의 호출 성공 여부가 아니다. |

활성 DB의 필수 연결 확인이 실패하면 앱 시작이 실패해야 한다. 실행 중 연결 실패·획득 및 명령 timeout은 기존 오류 envelope로 반환한다. 로그·응답에는 DSN·토큰·SQL·바인딩·드라이버 예외 원문을 포함하지 않는다.

## API 계약 확인

저장소 루트에서 실행한다. OpenAPI 생성은 앱의 스키마를 읽으며 lifespan·DB 연결·마이그레이션을 시작하지 않는다.

```bash
uv sync --locked
uv run --locked python scripts/export_openapi.py --check
```

`--check`는 생성 결과와 저장된 계약을 비교하고 차이가 있으면 실패한다. 정상적인 API 변경 후에는 아래 명령으로 계약 파일을 갱신하고, endpoint·인증·오류 스키마와 변경 사유를 함께 검토한다.

```bash
uv run --locked python scripts/export_openapi.py
uv run --locked python scripts/export_openapi.py --check
```

운영 중인 서버의 `/openapi.json`과 `/docs`에서도 실제 계약을 볼 수 있다. 게스트 발급을 제외한 사용자·모임 API의 Bearer 인증, 공통 오류 envelope와 endpoint별 응답 상태가 실제 동작과 일치해야 한다. 과거의 자동 생성 결과를 수작업으로 편집해 차이를 숨기지 않는다.

## 자동 검증과 CI

```bash
uv run --locked pytest -q -rs
uv run --locked ruff check .
uv run --locked ruff format --check .
uv build
```

DB를 지정하지 않은 기본 검증에서는 PostgreSQL 통합 테스트가 미실행 사유를 표시하고 skip한다. 이 결과를 실제 DB 통합 성공으로 보고하지 않는다. CI의 실제 PostgreSQL 검증은 폐기 가능한 로컬 PostgreSQL과 전용 `TEST_POSTGRES_URL`, `TEST_POSTGRES_ALLOW_DDL=1`을 사용한다. SQLite 결과로 대체하지 않는다.

전용 테스트 DB를 준비한 뒤 아래처럼 수행한다. 주소는 [루트 README의 로컬 PostgreSQL 예시](../../README.md#실제-postgresql-통합-검증)에 맞춰 설정한다. 실제 업무·Supabase 접속 URL을 테스트 변수에 복사하지 않는다.

```bash
TEST_POSTGRES_URL=postgresql://postgres@127.0.0.1:55432/trip_app_test \
TEST_POSTGRES_ALLOW_DDL=1 uv run --locked pytest tests/integration -q -rs
```

통합 테스트는 loopback 연결만 허용하고 무작위 업무 스키마를 생성·정리한다. null/queue 모드에서 세션 격리·commit/rollback·연결 상한·취소·timeout을 확인하고, 실제 Alembic 적용·비교·되돌리기·재적용을 확인한다. 서로 독립적인 두 API 클라이언트와 새 앱 lifespan을 사용한 모임 검증은 같은 DB에 저장한 인증·참여·조건이 서버 자원 재생성 후에도 유지되는지 확인한다. 재시작 후 메모리에 남아 있는 세션·연결을 사용해 통과시키지 않는다.

## 로컬 HTTP 재현

검증 전용 DB에 마이그레이션을 적용하고 서버를 실행한다. 명령은 로컬 검증용이며 원격 DB 배포 절차가 아니다. 토큰은 환경 변수나 테스트 클라이언트 메모리에서 전달하며 소스·문서·터미널 로그에 실제 값을 붙여 넣지 않는다. `curl -v`, 셸 tracing과 응답 전체 출력은 사용하지 않는다.

```bash
API_BASE_URL=http://127.0.0.1:8000
OWNER_TOKEN=$(curl --fail --silent --show-error "$API_BASE_URL/api/v1/users/sessions" \
  -H 'Content-Type: application/json' -d '{"display_name":"생성자"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
PEER_TOKEN=$(curl --fail --silent --show-error "$API_BASE_URL/api/v1/users/sessions" \
  -H 'Content-Type: application/json' -d '{"display_name":"참여자"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
curl --fail --silent --show-error "$API_BASE_URL/api/v1/users/me" \
  -H "Authorization: Bearer $OWNER_TOKEN"
curl --fail --silent --show-error "$API_BASE_URL/api/v1/users/me" \
  -H "Authorization: Bearer $PEER_TOKEN"
```

나머지 요청의 본문·응답은 [구현된 API 계약](../app/api/endpoint.md)을 따른다. 수동 검증에서도 두 토큰을 혼용하지 않는다.

1. 생성자는 유효한 위치와 새 UUID `Idempotency-Key`로 모임을 만든다. 재시도할 때 같은 키와 **같은 본문**을 유지해 모임·여행 ID가 동일한지 확인한다.
2. 생성자가 초대를 발급하고 참여자는 자신의 토큰·유효한 위치로 가입한다. 초대 원문은 환경 변수에만 보관하며 공유 로그에 남기지 않는다.
3. 각 토큰으로 같은 모임을 조회해 목적·상태 버전·참여자 구성이 일치하는지 확인한다. 다른 참여자의 정밀 좌표는 응답에 없어야 한다.
4. DB는 유지하고 서버 프로세스를 종료·재시작한다. 같은 토큰과 모임 ID로 다시 조회해 기존 참여·여행·조건이 유지되는지 확인한다. **조회·재접속을 위해 GPS를 새로 제출할 필요는 없다.**
5. 참여자의 목적 변경·초대 발급은 403, 생성자의 오래된 예상 버전 변경은 409, 폐기된 세션의 일반 인증은 401인지 확인한다.
6. 실제 위치 대신 합성 좌표를 사용하는 로컬 HTTP 요청은 서버의 형식·시간·정확도 검증만 확인한다. 이를 실제 GPS 수신 성공으로 기록하지 않는다.

테스트가 끝나면 토큰 변수를 해제하고 전용 데이터·서버·DB 컨테이너를 정리한다.

```bash
unset OWNER_TOKEN PEER_TOKEN API_BASE_URL
```

## Supabase와 실제 기기에서 남은 검증

실제 Supabase 주소·비밀번호·CA·역할은 운영 담당자가 환경으로 제공해야 한다. 현재 로컬 PostgreSQL 결과는 Supabase session 풀러·TLS 호스트/인증서 검증·역할 권한·리전·휴면·연결 한도를 검증한 결과가 아니다. 원격 마이그레이션은 대상·SQL·권한을 검토한 별도 배포 작업으로만 수행하고 일반 검증 명령에서 DDL을 자동 적용하지 않는다.

Android·iOS 앱 개발은 별도 후속 작업이다. GPS 권한 거절·재허용, 위치 서비스 꺼짐, 정확도·시각·실내외 수신, 앱 종료·재실행, 두 실제 기기의 네트워크 단절·복구는 기기에서 검증해야 한다. 백엔드 테스트만으로 이 검증을 완료한 것으로 표시하지 않는다.

## 추천부터 결정 기록까지

`TEST_POSTGRES_URL`과 `TEST_POSTGRES_ALLOW_DDL=1`을 설정한 뒤 `uv run --locked pytest -q -rs tests/integration/test_reconnect.py`를 실행한다. 모의 추천 도구를 주입한 두 ASGI 클라이언트와 실제 PostgreSQL로 기준 위치 전달, 조회 중 조건 변경, 결정 재전송, 타임라인 권한·정렬·페이지 이동과 서버 재시작 후 조회를 확인한다.

`uv run --locked pytest -q tests/test_recommendation_graph.py tests/test_recommendation_providers.py`는 그래프 분기와 HTTP 요청·응답 계약을 테스트한다. 실제 Google Maps MCP와 Tavily 호출에는 각 서비스 키와 이용 조건 확인이 필요하다. 테스트 PostgreSQL 이외 환경에는 마이그레이션을 별도 배포 작업으로 적용한다.
