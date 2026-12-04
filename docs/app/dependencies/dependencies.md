# dependencies: FastAPI 의존성 주입

`dependencies`는 API 요청에서 필요한 인증 정보·자원·도메인 서비스를 조립해 제공한다. 설치 패키지 목록을 두는 폴더가 아니다. 버전·router 등록은 `api`, 엔드포인트는 도메인의 `routers.py`, 업무 규칙은 도메인 서비스, 앱 공통 자원 수명은 `core`에서 관리한다. 현재 `resources.py`, `config.py`, `clients.py`, `db.py`, `services.py`로 앱 자원·설정·LLM 풀·DB 세션·상태 확인 서비스를 주입한다. `HTTPConnection`으로 HTTP/WebSocket에서 같은 앱 자원에 접근하며, `get_llm_pool`은 사용권을 대여하지 않는다. 게스트 인증 의존성도 구현했다. 나머지 업무 서비스와 체크포인트는 후속 설계다. [실행 안내](../../../README.md)를 참고한다.

## 파일과 제공 항목

| 코드 경로 제안 | 제공 항목 | 수명 |
| --- | --- | --- |
| `dependencies/auth.py` | 요청자 식별·세션 유효성·모임 접근 확인 | 요청 또는 메시지 처리 단위로 검증 |
| `dependencies/db.py` | Supabase PostgreSQL의 업무용 비동기 DB 세션 | 요청·작업 단위로 생성·종료 |
| `dependencies/clients.py` | 현재 앱의 LLM 풀, 필요한 외부 자원 참조 | lifespan이 소유한 앱 자원 재사용 |
| `dependencies/services.py` | 저장소·자원을 주입한 도메인 서비스 | 요청 또는 독립 작업 단위 조립 |

게스트 인증은 서버 발급 Bearer 토큰이며 해시로 검증한다. 계정 로그인·연결·복구는 미구현이다. 서비스에서 사용할 요청자 정보를 만들되, 앱·브라우저의 입력 ID만으로 본인과 권한을 확정하지 않는다. 모임 초대 코드와 본인 세션은 구분한다.

DB 제공자는 Supabase로 확정하며 앱은 FastAPI를 통해 업무 데이터에 접근한다. Supabase Auth·Storage·Realtime 사용 여부는 별도 결정이다. 서버의 SQL 연결에 사용자 JWT나 RLS 문맥이 자동 적용된다고 가정하지 않고 사용자·모임 권한을 검증한다.

## 자원 소유와 정리

LLM 풀은 `main.py`의 lifespan에서 생성·종료하고 의존성 함수는 `app.state`의 준비된 풀을 반환한다. 풀 참조를 반환하는 것은 슬롯 대여가 아니다. 실제 LLM 노드가 호출 직전에 사용권을 빌리고 반환한다. 요청 종료 시 공유 풀을 닫지 않는다. WebSocket에서도 같은 앱의 자원을 가져오되 연결마다 별도 풀을 만들지 않는다. [LLM 풀](../core/client.md)

Supabase PostgreSQL에 연결하는 SQLAlchemy·asyncpg 엔진과 세션 팩토리는 앱 자원으로 재사용하지만 `AsyncSession`은 요청·작업마다 새로 만든다. `yield` 의존성으로 종료를 보장하며, 쓰기 작업의 commit·rollback 경계는 서비스의 업무 단위로 명시한다. 요청 의존성에서 성공하면 무조건 commit하는 방식으로 업무 경계를 숨기지 않는다. [FastAPI yield 의존성](https://fastapi.tiangolo.com/tutorial/dependencies/dependencies-with-yield/)

엔진·연결 생성은 [core의 DB 자원 관리](../core/database.md)를 따른다. DB URL·연결 모드·스키마·TLS·풀 활성 여부·크기·동시 연결 상한·시간 제한은 [core/config](../core/config.md)에서 읽고 의존성은 준비된 자원만 주입한다. 도메인·의존성 함수 안에서 환경 변수·DSN을 다시 읽거나 요청마다 엔진을 생성하지 않는다. LangGraph 체크포인터는 업무 세션과 별도로 실행 범위의 psycopg 비동기 연결 또는 설정으로 활성화한 풀을 사용하며, `CHECKPOINT_*` 설정으로 생성한 실행 어댑터를 주입한다. 마이그레이션 연결은 요청 의존성으로 제공하지 않는다.

기본은 Supabase shared Supavisor session 연결과 `DB_POOL_MODE=null`의 SQLAlchemy `NullPool`이다. ORM의 `AsyncSession`은 계속 요청·작업별로 사용하고, `DB_MAX_CONCURRENT_CONNECTIONS`로 worker별 활성 연결 상한을 적용한다. 체크포인트는 `CHECKPOINT_DB_POOL_ENABLED=false`에서 실행별로 연결을 열고 닫으며 `CHECKPOINT_DB_MAX_CONCURRENT_CONNECTIONS`로 제한한다. shared session pooler, 앱의 DB 연결 풀, ORM 세션, LLM 풀은 서로 다른 개념이다. 앱 DB 풀의 비활성화가 LLM 풀의 수명 정책을 바꾸지 않는다.

`asyncio.gather()` 등으로 동시에 실행하는 task끼리 같은 `AsyncSession`을 공유하지 않는다. 동일 업무의 원자성이 필요하면 병렬화보다 하나의 명시적인 트랜잭션을 우선한다. LLM·지도·검색 응답을 기다리는 동안 긴 DB 트랜잭션을 유지하지 않는다. [SQLAlchemy 동시 task와 세션](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html#using-asyncsession-with-concurrent-tasks)

## 요청 이후 실행과 WebSocket

- 응답 후 작업은 식별자·검증된 입력을 전달받고 자신의 DB 세션과 필요한 LLM 사용권을 확보한다. 요청용 `Request`, 대여 중인 클라이언트, 요청 세션을 그대로 넘기지 않는다.
- 작업 실행기에서 FastAPI의 `Depends`가 자동 해석된다고 가정하지 않는다. 앱 자원과 세션 팩토리를 명시적으로 전달해 서비스를 조립한다.
- WebSocket 연결 동안 DB 세션·트랜잭션을 계속 점유하지 않는다. 필요한 조회·메시지 처리마다 짧게 열고 닫는다.
- 연결 시 인증뿐 아니라 만료·폐기·모임 탈퇴를 후속 처리에 반영한다. 모임 이벤트 알림을 받은 앱은 REST로 최신 상태를 복구할 수 있어야 한다.

## 검증 기준

인증 실패·모임 간 접근 차단, 앱 자원 누락, 요청·작업별 세션 격리, 예외·취소 뒤 정리와 공유 풀 유지, WebSocket 재접속·권한 변경을 확인한다. 테스트에서는 의존성 교체로 가짜 클라이언트·세션·요청자를 주입하고 각 테스트 뒤 교체 설정을 복원한다.

현재 `get_database`는 lifespan 자원을 반환하고 미설정이면 503을 반환한다. `get_db_session`은 yield로 `Database.session()`을 열어 요청 종료 시 정리하며 commit은 하지 않는다. task를 나눌 때 요청 세션을 공유하지 않고 task 안에서 새 `database.session()`을 연다. 생성 task와 다른 task의 세션 사용은 거절한다. WebSocket과 응답 후 작업도 이 짧은 작업 단위를 따른다.
