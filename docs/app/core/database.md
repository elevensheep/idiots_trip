# database: Supabase 연결과 비동기 세션

업무 DB는 개발 서버와 배포 환경에서 **Supabase가 관리하는 PostgreSQL**을 사용한다. ORM·트랜잭션·비동기 접근은 SQLAlchemy asyncio·asyncpg로 구현했다. PostgreSQL 16 컨테이너는 로컬·CI 통합 테스트에서 격리와 트랜잭션을 검증하는 데 사용한다. 실제 Supabase 프로젝트·session 풀러·TLS 연결은 아직 검증하지 않았다. LangGraph 체크포인트의 별도 psycopg 연결은 후속 설계다. [Supabase를 사용하는 서버 실행 안내](../../../README.md#설치와-실행)

앱은 FastAPI와 통신하고 백엔드가 SQL 연결을 관리한다. Supabase Auth·Storage·Realtime과 Python SDK의 Data API 사용은 별도 결정이다. DB 제공자 선택이 기존 게임 트랜잭션·참여 권한·사진 파일 정책을 자동 변경하지 않는다.

## 연결 방식과 풀의 구분

| 구분 | 초기 기준 | 의미 |
| --- | --- | --- |
| Supabase 접속 | 공유 풀러의 `session` 모드 | 무료 플랜에서도 사용 가능한 서버 측 접속 경로 |
| SQLAlchemy 앱 풀 | `DB_POOL_MODE=null` | `NullPool`로 연결 재사용을 끔. DB 세션 종료 뒤 실제 연결도 반환·종료 |
| 요청별 DB 세션 | 요청·독립 작업마다 생성 | 하나의 `AsyncSession`을 동시 task가 공유하지 않음 |
| 체크포인트 앱 풀 | `CHECKPOINT_DB_POOL_ENABLED=false` | 실행 범위에서 비동기 psycopg 연결을 열고 종료. 활성 연결 수는 제한 |
| LLM 클라이언트 풀 | 기존 앱 수명 풀 유지 | DB 세션·DB 연결 재사용과 별개의 외부 모델 호출 자원 |

무료 플랜도 공유 풀러를 제공하며 유료 전용 풀러와 구분된다. 장기 실행 백엔드가 IPv4만 사용할 때 session 모드를 선택할 수 있고, 직접 연결은 네트워크 지원 여부를 확인한다. 호스트·포트·사용자명은 프로젝트의 Connect 화면에서 가져온다. 지역 이름만으로 풀러 주소를 조립하지 않는다. [Supabase 연결 안내](https://supabase.com/docs/guides/database/connecting-to-postgres)

session 모드는 클라이언트가 연결을 보유하는 동안 DB 연결을 점유할 수 있다. 앱 풀을 끄면 재사용을 위한 유휴 연결을 줄일 수 있지만 연결 수립 비용이 생기므로 동시 요청·지연·한도를 실제로 검증한다. 무료 플랜에서 SQLAlchemy 앱 풀 자체가 금지되는 것은 아니며, 필요하면 설정으로 유한한 `queue` 풀을 켤 수 있다.

초기에는 transaction 모드를 사용하지 않는다. 해당 모드의 prepared statement·세션 상태·드라이버 제약을 검증하지 않은 채 URL만 바꾸거나 캐시 하나를 꺼서 호환된다고 가정하지 않는다. 마이그레이션과 체크포인트도 초기에는 직접 또는 검증한 session 연결로 처리한다.

## 코드와 설정의 책임

| 위치 | 책임 |
| --- | --- |
| `core/config.py` | URL·모드·스키마·TLS·풀 선택·연결 한도·시간 제한 검증 |
| `core/database.py` | 설정을 드라이버별 옵션으로 변환, 비동기 엔진·세션 팩토리·연결 상한 조립 |
| `main.py` | lifespan에서 DB 자원 준비·종료, 시작 실패 시 정리 |
| `dependencies/db.py` | 현재 앱의 세션 팩토리로 요청 세션 제공·정리 |
| 각 도메인의 repository | 주입된 세션으로 저장·조회. 접속 주소·환경 변수·연결 옵션을 직접 읽지 않음 |
| `agents` 실행 어댑터 | 설정에 따라 체크포인트 연결 또는 별도 풀을 주입받아 실행 범위 관리 |

환경별 조정값의 기준은 [config의 DB 설정 표](./config.md#supabase-db-설정)다. 풀 크기·timeout·접속 주소를 엔진 생성 함수 안에 상수로 숨기지 않는다. 스키마 변경은 설정값만 바꿔 끝내지 않고 대상 스키마 생성·데이터 이관·권한·마이그레이션 정합성을 함께 확인한다.

## 비동기 수명과 트랜잭션

1. 앱 시작 시 설정을 검증하고 엔진·세션 팩토리와 연결 상한 제어를 준비한다. 필수 DB 연결을 확인하고 실패하면 준비된 자원을 정리한다. 앱 풀을 꺼도 매 요청마다 엔진을 다시 만들지 않는다.
2. 요청·독립 작업이 자신의 세션을 만든다. 실제 연결 획득부터 반환까지 설정한 활성 연결 상한을 적용하고, DB 작업이 끝나면 성공·예외·취소 모두 정리한다.
3. commit·rollback은 서비스의 업무 단위로 제어한다. 게임 결과·결정과 타임라인 생성은 기존의 같은 트랜잭션 기준을 유지한다.
4. LLM·지도·검색·사진 전송을 기다리는 동안 업무용 DB 세션·트랜잭션을 장기 점유하지 않는다. WebSocket 연결 수명과 DB 세션 수명도 분리한다.
5. 향후 체크포인트 풀을 끄면 그래프 실행 범위의 비동기 연결을 사용하고 종료한다. 풀을 켜면 별도 psycopg 풀에서 빌린 연결을 반환한다. 어느 경우든 업무용 `AsyncSession`을 체크포인터에 넘기지 않는다.
6. 종료 시 새 작업을 막고 진행 작업·연결을 정리한 뒤 엔진과 선택적으로 생성한 풀을 닫는다. 체크포인트 테이블 준비·DDL은 배포 단계에서 관리한다.

활성 연결 예산은 **worker 수 × (업무용 연결 상한 + 체크포인트 연결 상한) + 관리·마이그레이션·Supabase 서비스의 여유 연결**을 고려한다. 앱 풀을 껐다는 이유만으로 연결 한도가 없어지는 것은 아니다. Supabase의 서버 측 풀 한도와 앱 풀 설정은 별도로 확인한다. [Supabase 연결 한도](https://supabase.com/docs/guides/database/connecting-to-postgres/pooling-and-limits)

## TLS·스키마·권한

SQLAlchemy·asyncpg URL과 psycopg DSN은 드라이버 계약이 다르다. `DATABASE_URL`은 비동기 SQLAlchemy 드라이버에 맞추고, 체크포인트·마이그레이션 URL은 해당 드라이버 형식으로 검증한다. `DB_SSL_MODE`를 asyncpg의 SSL 컨텍스트 등 적절한 옵션으로 변환하고, psycopg에는 지원되는 TLS 인자를 전달한다. 운영의 인증서·호스트 검증이 적용됐는지 실제 연결로 확인한다. [SQLAlchemy asyncpg 연결](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#asyncpg), [asyncpg TLS 옵션](https://magicstack.github.io/asyncpg/current/api/index.html#asyncpg.connection.connect)

업무·체크포인트 스키마는 명시적으로 설정하고, FastAPI 전용 테이블을 Data API에 의도치 않게 노출하지 않는다. 노출하지 않는 스키마·권한을 검증하며 Supabase 관리 스키마를 업무 마이그레이션 대상으로 삼지 않는다. Data API를 사용한다면 별도의 grants·RLS 정책을 설계한다. [Supabase API 접근 제어](https://supabase.com/docs/guides/api/securing-your-api)

SQL 연결에 FastAPI 사용자의 JWT·모임 권한이 자동 적용된다고 가정하지 않는다. 서비스에서 본인·모임·여행 범위를 검증하고, RLS를 사용하는 경우 실제 DB 역할과 요청 문맥 전달·정리를 따로 검증한다. 마이그레이션 계정과 런타임 계정의 권한도 구분한다.

## 검증 기준

- 무료 프로젝트의 session 접속, URL·TLS·CA·계정 오류와 잘못된 모드 설정.
- `null` 모드의 연결 종료·상한, 선택 `queue` 모드의 재사용·획득 timeout·반환.
- 후속 checkpoint 풀 off/on, 실행 취소·예외 후 연결 정리와 재시작 복구.
- 게임·기록 트랜잭션 원자성, 다른 모임 접근 차단, 업무·체크포인트 스키마 격리.
- worker 증가 시 실제 연결 예산, 설정별 테스트 격리와 자격 증명 마스킹.

문서 검증과 실제 Supabase 연동 검증을 구분한다. 무료 프로젝트의 실제 한도·리전·연결 지연을 확인하기 전에는 특정 동시 접속 수나 응답 시간을 보장하지 않는다.

## 적용된 업무 DB 기반

`Database(settings)`는 앱별 엔진·세션 팩토리·연결 한도를 구성한다. `DB_ENABLED=false`이면 lifespan에서 DB를 만들지 않고 readiness는 `database=unconfigured`를 반환한다. 활성화한 경우 시작 전 `check_connection()`의 SELECT 성공이 필수이며 readiness에서도 다시 확인한다. 스키마 준비·테이블 생성·마이그레이션은 시작 시 실행하지 않는다.

사용권은 SQLAlchemy 풀의 실제 연결 수립·checkout에서 획득해 checkin·물리 종료까지 유지한다. `null`과 `queue` 모두 상한·획득 제한을 적용한다. 세션을 만들기만 해서는 사용권을 점유하지 않고 commit/rollback으로 연결을 반환하면 세션 객체가 살아 있어도 해제한다. queue는 유한한 재사용 연결 수를 별도로 제한한다. 이 경계는 SQLAlchemy 2.0 내부 풀 확장 지점에 의존하므로 잠금 버전과 연결 성공·실패·취소 회귀 테스트를 유지한다.

`async with database.session()`은 task 소유 세션을 제공하고 성공 시 자동 commit하지 않는다. 사용 후 미완료 트랜잭션·연결을 정리하며 반복 취소에도 정리를 마친다. 세션 정리 제한이 끝나면 연결을 무효화하고, queue 종료 중 한 연결이 지연돼도 나머지 유휴 연결 정리를 계속한다. 런타임은 연결 기본값 외에 트랜잭션마다 `SET LOCAL search_path/statement_timeout/lock_timeout`을 적용한다. DB·드라이버 예외는 안전한 DB 오류로 바꾸며 SQL·바인딩·DSN을 응답과 엔진 진단 로그에 남기지 않는다. 업무에서 무결성 예외를 처리하려면 서비스의 트랜잭션 범위 안에서 처리한다.

공통 `Base`는 논리 업무 스키마 `app`과 제약 이름 규칙을 정의한다. 런타임은 `DB_SCHEMA`로 번역하고 Alembic은 같은 실제 스키마의 metadata를 비교한다. 전용 마이그레이션 계정·미리 준비한 업무 스키마를 요구하며 관리 스키마·미등록 테이블은 자동 생성 대상에서 제외한다. 현재 0001_participation revision으로 사용자·세션·모임·참여·초대·최소 여행 테이블을 구성한다. [마이그레이션 안내](../../../migrations/README.md)를 따른다.
