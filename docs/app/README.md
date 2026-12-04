# 백엔드 구조와 폴더별 책임

FastAPI 백엔드는 공통 기반인 `api`, `core`, `dependencies`, `utils`와 아래 업무 도메인으로 구성한다. 사용자·게임뿐 아니라 여행·타임라인·사진·에이전트 히스토리도 MVP의 독립된 책임으로 포함한다. `api`는 API 버전과 도메인 router 등록을 관리하고, 각 도메인의 `routers.py`는 엔드포인트를 정의해 요청을 서비스에 전달한다. LLM 클라이언트는 FastAPI 앱 수명에 맞춘 풀로 관리하며 외부 I/O는 비동기로 처리한다.

기존 `src/trip_app` 아래에 FastAPI 기반·비동기 lifespan·설정·JSON 로그·LLM 풀·비동기 업무 DB·의존성 주입과 버전별 router, 공통 metadata·Alembic 환경을 구현했다. `health/`와 게스트 users·meetings API가 요청을 처리하며 나머지 업무 도메인의 router는 확장 지점이다. 사용자·세션·모임·참여·초대·최소 여행 저장을 구현했다. 나머지 업무 저장·서비스·그래프는 앞으로의 구현 기준이다. 실제 로컬 PostgreSQL로 DB 기반을 검증했으며 Supabase·외부 LLM·도구 연결은 아직 검증하지 않았다. [루트 README](../../README.md)에서 실행·검증·교체 계약을 확인한다.

## 폴더 안내

| 폴더 | 역할 | 기준 문서 |
| --- | --- | --- |
| `health/` | 구현된 생존·앱 자원 준비 확인 router·schema·service | [실행 안내](../../README.md) |
| `api/` | API 버전·공통 prefix·도메인 router 등록 | [API 구조](./api/api.md), [엔드포인트 초안](./api/endpoint.md) |
| `core/` | 앱 공통 설정·Supabase DB 연결·로그·외부 자원 수명 관리 | [공통 기반](./core/core.md), [설정](./core/config.md), [DB 연결과 세션](./core/database.md), [로그](./core/logger.md), [LLM 클라이언트 풀](./core/client.md) |
| `dependencies/` | 인증·권한과 DB·LLM 풀·서비스의 FastAPI 의존성 주입 | [의존성 주입](./dependencies/dependencies.md) |
| `users/` | 사용자 식별·프로필·세션의 업무 규칙과 저장 | [사용자 도메인](./users/users.md) |
| `meetings/` | 모임·참여자·초대·현재 목적·GPS 준비 상태 | [모임 도메인](./meetings/meetings.md) |
| `trips/` | 여행의 식별·표시 정보·모임 연결·기록 보관 범위 | [여행 도메인](./trips/trips.md) |
| `games/` | 게임 라운드·참여·집계·결과의 업무 규칙과 저장 | [게임 도메인](./games/games.md) |
| `decisions/` | 실제 최종 선택·수용·변경 이력과 원본 추천·게임 연결 | [결정 도메인](./decisions/decisions.md) |
| `timeline/` | 활동·자유 기록과 게임·결정 사건을 시간순으로 저장·조회 | [타임라인 도메인](./timeline/timeline.md) |
| `photos/` | 기록에 연결된 사진 메타데이터·업로드·열람·삭제 | [사진 도메인](./photos/photos.md) |
| `agents/` | LangGraph 상태·노드·분기·문맥 구성과 실행·복구 제어 | [에이전트 도메인](./agents/agents.md) |
| `histories/` | 대화·추천·반응·실행·도구 이력·문맥 요약의 저장·조회 | [히스토리 도메인](./histories/histories.md) |
| `utils/` | 특정 도메인에 종속되지 않는 작은 공통 함수 | [유틸리티](./utils/utils.md) |

## 실제 코드 배치 기준

아래는 미구현 업무 파일도 포함하는 전체 구조 기준이다. 현재 구현 범위는 위 설명과 실제 `src/trip_app` 파일을 따른다.

```text
src/trip_app/
  __init__.py
  main.py                   # 앱 생성, lifespan, 공통 예외 처리, 라우터 연결
  api/
    router.py               # 지원 버전 연결
    v1/
      router.py             # /api/v1 아래 도메인 routers 등록
  core/
    config.py               # 환경 설정과 검증
    database.py             # Supabase DB 엔진·세션 팩토리·연결 정책 조립
    models.py               # 공통 Base·업무 스키마 토큰·제약 이름 규칙
    logger.py               # 구조화 로그 설정
    client.py               # 비동기 LLM 어댑터와 풀 수명 관리
    resources.py            # 준비된 앱 자원 묶음
  health/                   # 구현된 상태 확인 routers·schemas·service
  dependencies/
    auth.py                 # 요청자·모임 접근 권한
    db.py                   # 요청/작업별 DB 세션 제공
    resources.py            # HTTPConnection으로 앱 자원 접근
    config.py               # 현재 앱 설정 주입
    clients.py              # 앱이 소유한 LLM 풀 접근
    services.py             # 도메인 서비스 조립
  users/
    routers.py
    schemas.py
    models.py
    repository.py
    service.py
  games/
    routers.py
    schemas.py
    models.py
    repository.py
    service.py
  meetings/                 # 참여·초대·목적·GPS 상태
  trips/                    # 여행·기록 보관 단위
  decisions/                # 최종 결정과 변경 이력
  timeline/                 # 활동·자유·게임·결정 이벤트
  photos/                   # 사진 메타데이터·업로드·파일 접근
  agents/                   # routers·service, state·nodes·routing·graph·context
  histories/                # 대화·추천·반응·실행·요약 영속 저장
  utils/
```

각 업무 도메인은 필요에 따라 `routers.py`, `schemas.py`, `models.py`, `repository.py`, `service.py`로 나눈다. `routers.py`는 얇은 요청 핸들러, `models.py`는 저장 모델, `schemas.py`는 입출력 데이터 계약, `repository.py`는 저장·조회, `service.py`는 업무 규칙을 담당한다. 모든 도메인에 외부 API를 만들 필요는 없으며, `histories` 같은 내부 저장 기능은 다른 도메인 서비스에서 호출할 수 있다.

`api/v1/router.py`는 도메인의 router를 등록하고 버전 prefix·공통 의존성을 관리한다. 엔드포인트의 경로·메서드·입출력 계약과 요청 핸들러는 도메인의 `routers.py`에서 관리한다. 앱 생성·공통 자원 조립은 `main.py`에서 수행하고, 모듈 import 시 연결이나 작업을 시작하지 않는다.

LangGraph의 상태·노드·분기는 `agents`, 업무 히스토리 저장은 `histories`, 공통 LLM 풀은 `core`로 나눈다. 기록 기능을 `core`나 `utils`에 몰아넣지 않는다. 각 기능의 완료 기준은 [MVP](../planning/mvp.md)를 따른다.

## 기록 도메인의 관계

| 데이터 | 원본을 관리하는 도메인 | 연결·노출 |
| --- | --- | --- |
| 여행과 접근 범위 | `trips`, 참여·권한은 `meetings`·`users`와 연결 | `trip_id`·`meeting_id`로 기록 범위 검증 |
| 실제 제출·게임 결과 | `games` | 확정 결과와 당시 스냅샷을 `timeline`에 한 번 기록 |
| 최종 선택과 변경 이력 | `decisions` | 원본 게임·추천을 참조하고 결정 사건을 `timeline`에 기록 |
| 활동·자유 기록과 시간순 사건 | `timeline` | 기록별 `event_id`, 발생 시각·작성자·소스 참조 보존 |
| 사진과 파일 상태 | `photos` | 각 사진은 한 `event_id`에 연결, 파일은 비공개 객체 스토리지 |
| 대화·추천·반응·실행·도구 이력·요약 | `histories` | 대화 UI와 다음 요청의 문맥, 관련 게임·결정·기록 ID 참조 |
| 그래프 체크포인트 | `agents`의 체크포인트 저장소 | `conversation_id`와 `thread_id`를 연결해 실행 복구 |

초기에는 **모임 하나 → 여행 하나 → 여행 타임라인 하나**를 연결하고 생성 시 빈 기록 공간을 준비한다. 사전 일정·기간 입력은 시작 조건이 아니다. 모임의 실시간 진행 상태와 여행의 장기 보관 범위는 구분한다.

게임 결과, 최종 결정, 실제 활동은 서로 다른 사실이다. 게임 결과만으로 방문 완료를 만들지 않고, 대화·추천마다 타임라인 카드를 생성하지 않는다. 사진 추가·재게임·추천 변경으로 과거 사건의 발생 시각이나 결과를 덮어쓰지 않는다.

게임·결정 확정과 해당 타임라인 생성은 같은 업무 트랜잭션으로 처리하는 안을 기본으로 한다. 원본 식별자·기록 유형의 고유성으로 중복을 방지하고 커밋 뒤 알린다. 필요한 기록 작성 인터페이스를 서비스에 주입하고, `timeline`이 게임 서비스를 역으로 호출하는 순환 의존을 만들지 않는다. 대화·체크포인트·사진 파일의 저장과 삭제는 각각의 수명에 따라 조율한다.

## 의존 관계와 처리 흐름

```mermaid
flowchart TD
    M[main.py · 앱 수명] --> C[core · 설정 / 로그 / LLM 풀]
    M --> A[api · 버전 / router 등록]
    A --> H[도메인 routers · 엔드포인트]
    H --> D[dependencies · 요청자 / 자원 / 서비스 조립]
    D --> C
    D --> S[도메인 service]
    H --> S
    S --> R[도메인 repository]
    R --> DB[(Supabase PostgreSQL)]
    S --> P[주입된 LLM 풀 / 도구 어댑터]
```

도메인의 `routers.py`는 인증 의존성 연결·입력 검증·서비스 호출·응답 변환을 맡고, `api`는 버전·prefix·router 등록에 집중한다. 서비스는 게임 집계와 접근·상태 전이 같은 업무 규칙을 처리하고 HTTP 요청 객체에 의존하지 않는다. 저장소는 DB 접근을 맡고 HTTP 응답을 만들지 않는다. `core`는 도메인이나 API를 역으로 import하지 않는다.

DB는 Supabase PostgreSQL을 사용한다. 환경별 연결·스키마·TLS·한도·시간 제한·앱 연결 재사용 정책은 [config](./core/config.md#supabase-db-설정)에 두고 [database](./core/database.md)에서 조립한다. 초기에는 무료 플랜의 session 연결과 앱 풀 비활성을 기준으로 하며 요청별 DB 세션·LLM 풀과 구분한다. Supabase Auth·Storage·Realtime은 별도 결정이다.

LLM 풀·공유 그래프 객체에 요청별 메시지·GPS·대화 상태를 전역 가변 필드로 보관하지 않는다. 그래프 입력·상태는 실행별로 전달하고, 대화 연속성과 체크포인트는 서버가 검증한 대화·스레드 범위로 관리한다. 대화 상태는 [에이전트 히스토리](../planning/agent-history.md), 여행 기록은 [타임라인 정책](../product/timeline.md)에 따라 별도로 저장한다.

## 비동기 처리 기준

- 네트워크·DB I/O가 있는 엔드포인트·서비스·저장소·그래프 노드는 `async def`와 비동기 API를 사용한다. 함수 선언만 비동기로 바꾸고 내부에서 동기 SDK를 호출하지 않는다. [FastAPI 동시성 안내](https://fastapi.tiangolo.com/async/)
- 서로 독립적인 I/O만 한도 안에서 병렬화한다. 같은 대화의 추천 실행은 순서를 보존하고, 게임 집계의 일관성은 트랜잭션과 DB 제약으로 보장한다.
- 앱 단위 자원과 요청·작업 단위 상태를 구분한다. LLM 풀은 재사용하지만 DB 세션·입력·결과는 작업별로 분리한다. 자세한 기준은 [의존성 주입](./dependencies/dependencies.md)을 따른다.
- 긴 추천은 실행 식별자와 상태로 관리한다. 응답 후 실행은 앱이 추적하는 작업이나 별도 작업 실행기로 소유하며, 단순히 `asyncio.create_task()`만 호출하고 유실시키지 않는다. 프로세스 내 작업은 재시작으로 사라질 수 있으므로 DB 상태·체크포인트와 복구 정책을 함께 구현한다.
- 동기 전용 I/O나 사진 디코딩 등은 적절한 실행기로 분리한다. 무거운 CPU 작업은 별도 프로세스·작업 실행기를 검토한다. 비동기화만으로 영속 작업 큐나 여러 프로세스 간 동기화가 생기지는 않는다.

전체 기술 선택은 [기술 스택](../planning/tech-stack.md), 각 기능의 완료 기준은 [MVP](../planning/mvp.md)를 따른다.
