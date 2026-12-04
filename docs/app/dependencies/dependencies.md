# dependencies: FastAPI 의존성 주입

`dependencies`는 API 요청에서 필요한 인증 정보·자원·도메인 서비스를 조립해 제공한다. 설치 패키지 목록을 두는 폴더가 아니다. 버전·router 등록은 `api`, 엔드포인트는 도메인의 `routers.py`, 업무 규칙은 도메인 서비스, 앱 공통 자원 수명은 `core`에서 관리한다. 현재는 설계 단계다.

## 파일과 제공 항목

| 코드 경로 제안 | 제공 항목 | 수명 |
| --- | --- | --- |
| `dependencies/auth.py` | 요청자 식별·세션 유효성·모임 접근 확인 | 요청 또는 메시지 처리 단위로 검증 |
| `dependencies/db.py` | 업무용 비동기 DB 세션 | 요청·작업 단위로 생성·종료 |
| `dependencies/clients.py` | 현재 앱의 LLM 풀, 필요한 외부 자원 참조 | lifespan이 소유한 앱 자원 재사용 |
| `dependencies/services.py` | 저장소·자원을 주입한 도메인 서비스 | 요청 또는 독립 작업 단위 조립 |

인증 토큰 형식·로그인 방식은 미정이다. 서비스에서 사용할 요청자 정보를 만들되, 앱·브라우저의 입력 ID만으로 본인과 권한을 확정하지 않는다. 모임 초대 코드와 본인 세션은 구분한다.

## 자원 소유와 정리

LLM 풀은 `main.py`의 lifespan에서 생성·종료하고 의존성 함수는 `app.state`의 준비된 풀을 반환한다. 풀 참조를 반환하는 것은 슬롯 대여가 아니다. 실제 LLM 노드가 호출 직전에 사용권을 빌리고 반환한다. 요청 종료 시 공유 풀을 닫지 않는다. WebSocket에서도 같은 앱의 자원을 가져오되 연결마다 별도 풀을 만들지 않는다. [LLM 풀](../core/client.md)

DB 엔진·세션 팩토리는 앱 자원으로 재사용하지만 `AsyncSession`은 요청·작업마다 새로 만든다. `yield` 의존성으로 종료를 보장하며, 쓰기 작업의 commit·rollback 경계는 서비스의 업무 단위로 명시한다. 요청 의존성에서 성공하면 무조건 commit하는 방식으로 업무 경계를 숨기지 않는다. [FastAPI yield 의존성](https://fastapi.tiangolo.com/tutorial/dependencies/dependencies-with-yield/)

`asyncio.gather()` 등으로 동시에 실행하는 task끼리 같은 `AsyncSession`을 공유하지 않는다. 동일 업무의 원자성이 필요하면 병렬화보다 하나의 명시적인 트랜잭션을 우선한다. LLM·지도·검색 응답을 기다리는 동안 긴 DB 트랜잭션을 유지하지 않는다. [SQLAlchemy 동시 task와 세션](https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html#using-asyncsession-with-concurrent-tasks)

## 요청 이후 실행과 WebSocket

- 응답 후 작업은 식별자·검증된 입력을 전달받고 자신의 DB 세션과 필요한 LLM 사용권을 확보한다. 요청용 `Request`, 대여 중인 클라이언트, 요청 세션을 그대로 넘기지 않는다.
- 작업 실행기에서 FastAPI의 `Depends`가 자동 해석된다고 가정하지 않는다. 앱 자원과 세션 팩토리를 명시적으로 전달해 서비스를 조립한다.
- WebSocket 연결 동안 DB 세션·트랜잭션을 계속 점유하지 않는다. 필요한 조회·메시지 처리마다 짧게 열고 닫는다.
- 연결 시 인증뿐 아니라 만료·폐기·모임 탈퇴를 후속 처리에 반영한다. 모임 이벤트 알림을 받은 앱은 REST로 최신 상태를 복구할 수 있어야 한다.

## 검증 기준

인증 실패·모임 간 접근 차단, 앱 자원 누락, 요청·작업별 세션 격리, 예외·취소 뒤 정리와 공유 풀 유지, WebSocket 재접속·권한 변경을 확인한다. 테스트에서는 의존성 교체로 가짜 클라이언트·세션·요청자를 주입하고 각 테스트 뒤 교체 설정을 복원한다.
