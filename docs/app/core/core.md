# core: 공통 기반과 앱 자원

`core`는 FastAPI 앱 전체가 사용하는 설정, 로그와 외부 자원 관리 코드를 둔다. 사용자·게임의 업무 규칙과 엔드포인트는 해당 도메인에 두고, API 버전·router 등록은 `api`에서 관리한다. 설정·JSON 로그·비동기 LLM 풀·업무 DB 엔진·세션·앱 자원 묶음은 구현했다. 공통 metadata와 Alembic 환경도 구성했으며 지도·검색·체크포인트 자원은 후속 설계다. [실행 안내](../../../README.md)를 참고한다.

## 파일별 책임

| 코드 경로 제안 | 책임 | 문서 |
| --- | --- | --- |
| `src/trip_app/core/config.py` | 환경 변수 로딩·형식·범위 검증, 설정 객체 제공 | [환경 설정](./config.md) |
| `src/trip_app/core/database.py` | Supabase PostgreSQL 엔진·세션 팩토리·설정별 연결 정책 조립 | [DB 연결과 세션](./database.md) |
| `src/trip_app/core/models.py` | 공통 Base·제약 이름 규칙·업무 스키마 토큰 | [DB 연결과 세션](./database.md) |
| `src/trip_app/core/logger.py` | 로그 초기화, 요청·실행 식별자 연결, 민감 정보 제거 | [로깅](./logger.md) |
| `src/trip_app/core/client.py` | 비동기 LLM 클라이언트 어댑터·풀 생성·대여·반환·종료 | [LLM 클라이언트 풀](./client.md) |

DB는 Supabase PostgreSQL을 사용한다. DB 연결·스키마·TLS·앱 풀 활성 여부·한도·시간 제한은 `core/config.py`에서 검증해 `core/database.py`에 전달한다. 초기에는 session 연결과 앱 연결 재사용 비활성 정책을 기준으로 한다. 체크포인트 연결과 외부 검색·지도 연결도 앱 자원으로 조립하고, 서로 다른 자원을 하나의 LLM 풀 객체로 섞지 않는다.

## 앱 수명

`main.py`의 FastAPI `lifespan`에서 검증된 설정을 읽고 앱 자원을 생성한다. 준비된 자원 묶음을 `app.state` 등에 보관하고 [dependencies](../dependencies/dependencies.md)가 가져다 제공한다. 종료 시 새 작업 수락을 중지하고 진행 작업을 제한 시간 안에 정리한 뒤 클라이언트·풀·DB 엔진을 해제한다. 초기화가 중간에 실패해도 이미 생성한 자원을 닫도록 `AsyncExitStack` 같은 구조를 사용한다. [FastAPI lifespan](https://fastapi.tiangolo.com/advanced/events/)

자원은 앱 인스턴스·worker 프로세스마다 따로 존재한다. 테스트에서 앱을 두 개 만들면 각자의 자원을 갖는다. import 시 만든 전역 SDK 객체·전역 DB 세션으로 대체하지 않는다. 여러 worker의 호출 한도와 WebSocket 연결도 자동으로 공유되지 않는다.

## 경계

- `core`에서 `api`, `users`, `games`를 import하지 않는다. 앱 조립부가 필요한 의존성을 연결한다.
- 설정·자원 수명·외부 연결 오류를 관리하며 게임 점수·모임 권한·추천 순서는 도메인에 둔다.
- LLM 제공자별 차이는 어댑터 안에 두고, 서비스에는 필요한 호출 계약과 풀을 전달한다.
- 공통 오류의 HTTP 상태 변환은 API 또는 앱의 예외 처리 계층에서 수행한다.

## 검증 기준

앱별 초기화·종료, 초기화 실패 후 정리, 테스트 간 자원 격리, 종료 중 대기·실행 작업 정리를 검증한다. 풀의 세부 기준은 [클라이언트 문서](./client.md)를 따른다. lifespan을 실제 실행하는 테스트 구성을 사용한다. [FastAPI 수명주기 테스트](https://fastapi.tiangolo.com/advanced/testing-events/)
