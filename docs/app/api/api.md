# API: 버전과 라우팅

`api/`는 API 버전과 도메인 router 등록을 관리한다. 각 엔드포인트는 도메인의 `routers.py`에서 정의하고, 요청을 서비스에 전달해 응답으로 변환한다. 업무 규칙은 서비스에 둔다.

- 상태: 사용자 요청에 따른 구조 기준 / 아래 코드 경로와 API 계약은 구현 초안
- FastAPI·`/api/v1` 버전별 router와 `health` 도메인의 생존·준비 API를 구현했다. users·meetings의 게스트 인증·모임 참여 API를 구현했고 나머지 업무 도메인의 router는 확장 지점이다. [실행 명령](../../../README.md)을 참고한다.
- [endpoint 설계](./endpoint.md)는 각 도메인의 API 목록과 통신 규칙을 모은 문서다.

## 코드 배치 기준

문서는 `docs/app/api/`에 두고, 구현은 기존 `src/trip_app` 아래에 배치했다. 다음은 전체 구조 기준이며 `auth.py` 등 후속 구현 파일도 포함한다. 요청 세션의 `db.py`는 구현했다. 실제 파일과 미구현 경계는 [백엔드 구조](../README.md)를 따른다.

```text
src/trip_app/
├── main.py                         # FastAPI 생성, lifespan 연결, 최상위 router 등록
├── api/
│   ├── router.py                   # /api 아래 지원 버전 등록
│   └── v1/
│       └── router.py               # /v1 아래 도메인 routers 등록
├── core/
│   └── client.py                  # 앱 수명주기에 연결할 LLM 자원 관리
├── dependencies/
│   ├── auth.py                    # 세션·권한 의존성
│   ├── db.py                      # 요청 단위 DB 세션
│   └── clients.py                 # 앱에서 관리하는 LLM 자원 주입
├── users/routers.py                # 사용자 요청 핸들러
├── games/routers.py                # 게임 요청 핸들러
├── meetings/                      # 모임·참여·GPS
├── trips/                         # 여행 보관 범위
├── decisions/                     # 최종 선택·변경 이력
├── timeline/                      # 활동·게임·결정 사건
├── photos/                        # 사진 상태·파일 접근
├── agents/                        # 그래프 실행·공개 응답
└── histories/                     # 대화·추천·실행·요약 저장
```

`api/router.py`에서 버전별 router를 등록하고 `api/v1/router.py`에서 도메인의 `routers.py`를 연결한다. `/api`, `/v1` 같은 prefix는 해당 단계에서 한 번만 부여한다. 경로·메서드·입력·응답 정의와 요청 핸들러는 해당 도메인의 `routers.py`에서 관리한다. [FastAPI APIRouter 안내](https://fastapi.tiangolo.com/tutorial/bigger-applications/)

요청 연결은 `main.py → api/router.py → api/v1/router.py → <domain>/routers.py → service.py` 순서다. `api`는 라우터를 조립하고 도메인 router는 실제 요청을 처리한다.

도메인별 책임은 [전체 구조](../README.md)의 폴더 안내를 따른다. 여행·타임라인·사진은 각각 `trips`·`timeline`·`photos`, 대화·추천·실행 이력은 `histories`, 그래프 실행·복구는 `agents`에서 관리한다. 문서 폴더와 설계가 존재하는 것을 서비스 구현 완료로 취급하지 않는다.

## 계층별 책임

| 계층 | 담당할 일 |
| --- | --- |
| 버전 router | 지원 API 버전, prefix, tags, 공통 dependency 등록 |
| 도메인 router의 endpoint | 경로·메서드·요청/응답 스키마·상태 코드 선언, dependency로 받은 서비스 호출 |
| 도메인 service | 모임 권한·게임 상태·중복 처리·트랜잭션·업무 오류 등 실제 규칙 |
| repository | 도메인 데이터의 비동기 저장·조회 |
| dependency | 요청자의 세션·권한 확인, 요청 단위 DB 세션, 앱 수명주기의 LLM 자원을 필요한 계층에 전달 |

endpoint 안에 게임 집계, SQL 직접 실행, LangGraph 노드 구성, LLM client 생성·종료를 넣지 않는다. 서비스는 HTTP 요청 객체에 직접 의존하지 않고 필요한 작성자·모임 범위·입력·자원을 명시적으로 받도록 구성한다. 도메인 오류는 공통 API 오류 계약으로 변환하고 내부 예외·원시 제공자 오류를 그대로 앱에 노출하지 않는다.

`histories`처럼 내부 저장 기능을 제공하는 도메인에 별도 외부 경로를 강제로 만들지 않는다. 대화·추천 조회는 `agents`의 공개 router에서 히스토리 서비스를 호출할 수 있으며, 원시 도구 이력·체크포인트를 사용자 API로 공개하지 않는다.

## 비동기와 자원 주입

- DB·LLM·Google Maps MCP·검색·객체 저장소 I/O 경로는 비동기 API와 `await`를 사용한다. endpoint의 `async def` 선언만으로 동기 SDK 호출이 비동기로 바뀌지는 않는다. [FastAPI 비동기 안내](https://fastapi.tiangolo.com/async/)
- LLM client와 연결 풀은 FastAPI `lifespan`에서 초기화하고 종료한다. 요청에서는 관리 중인 자원을 dependency로 얻고, 요청마다 client나 pool을 새로 만들지 않는다. 구체적인 대여·반납·동시성·종료 정책은 [client 관리](../core/client.md)를 따른다. [FastAPI lifespan 안내](https://fastapi.tiangolo.com/advanced/events/)
- 인증된 요청자, 모임 권한, 요청 단위 DB 세션은 서로 구분한다. 앱 전역 LLM 자원에 사용자 대화·현재 GPS·게임 상태를 가변 필드로 보관하지 않는다.
- 서로 다른 모임의 요청은 비동기로 처리하되 같은 대화의 LangGraph 실행은 서비스 계층에서 순서를 보장한다. 도메인 서비스가 지키는 트랜잭션·잠금 범위를 endpoint에서 우회하지 않는다.
- 요청·대기·외부 호출에 한도를 둔다. 게임 제출·상태 조회 같은 짧은 요청이 LLM 실행 완료까지 기다리지 않도록 추천은 실행 ID를 돌려주는 비동기 작업 계약으로 분리한다.
- 재시작 후 복구가 필요한 에이전트 실행은 상태·요청을 먼저 저장한다. 프로세스 메모리의 task 생성만으로 처리 접수와 실행 복구를 보장했다고 간주하지 않는다. 실행 스케줄링 방식은 구현 시 확정한다.

## 버전과 계약 관리

초기 버전은 `/api/v1`을 제안한다. 앱이 의존하는 응답 필드의 의미·필수 입력·동작이 호환되지 않게 바뀌면 새 버전을 검토하고, 구버전 지원·종료 범위를 함께 기록한다. Python 패키지 버전과 HTTP API 버전은 별도로 관리한다.

REST 계약은 Pydantic 스키마·FastAPI OpenAPI를 기준으로 유지한다. WebSocket 이벤트는 별도 스키마로 관리하며 [endpoint 문서](./endpoint.md)의 이벤트 규칙과 앱 타입을 함께 갱신한다. 현재 `/openapi.json`에 상태 확인 API의 OpenAPI를 제공한다. 업무 API·앱 타입·WebSocket 계약 생성은 아직 구현하지 않았다.

## 구현 시 확인할 항목

- 최상위·버전·도메인 router가 한 번씩 연결되고 예상 경로·상태 코드가 OpenAPI에 나타난다.
- endpoint의 유효성 검사와 도메인 서비스의 권한·상태 검사가 함께 동작한다.
- 사용자 입력의 `user_id`를 믿고 다른 참여자의 게임 제출·사진·대화를 수정할 수 없다.
- 동시·중복·늦은 요청과 외부 도구 실패가 공통 오류로 전달되며 비밀값이 응답·로그에 남지 않는다.
- LLM 자원의 초기화·종료와 요청 취소·시간 초과·실패 후 자원 반납을 확인한다.
- WebSocket 재연결과 이벤트 누락 뒤 REST 조회로 서버의 최신 상태를 복원한다.

상위 설계는 [앱 구조](../README.md), [core](../core/core.md), [의존성 주입](../dependencies/dependencies.md), [기술 스택](../../planning/tech-stack.md), [에이전트 히스토리](../../planning/agent-history.md)를 참고한다.
