# 백엔드 구현 현황과 인수인계

PR #7의 커밋 `ec2f0fb` 이후 후보 점수 게임과 Supabase 실행 설정을 로컬 작업 트리에 반영했다. 아래 PR 상태는 기존 인수인계에 기록된 기준이다.

## GitHub 반영 상태

| PR | 내용 | 확인 상태 |
| --- | --- | --- |
| [#4](https://github.com/elevensheep/idiots_trip/pull/4) | FastAPI와 비동기 PostgreSQL·Alembic 기반 | `main` 병합 |
| [#5](https://github.com/elevensheep/idiots_trip/pull/5) | 게스트 인증, GPS 기반 모임 참여 | `main` 병합 |
| [#6](https://github.com/elevensheep/idiots_trip/pull/6) | OpenAPI 계약, PostgreSQL CI, 클라이언트 재접속 검증 | `main` 병합 |
| [#7](https://github.com/elevensheep/idiots_trip/pull/7) | 추천·최종 결정·타임라인, 그래프 구조 개편, 복불복 서비스 연동 계약 | `main` 병합 |

## 구현 완료

| 영역 | 현재 동작 | 참고 |
| --- | --- | --- |
| 서버와 DB | FastAPI lifespan, 비동기 LLM 풀, SQLAlchemy·asyncpg 요청별 세션, 연결 한도·타임아웃, DB 준비 상태 확인, Alembic. 업무와 마이그레이션 연결을 분리했다. | [DB 연결](../app/core/database.md) |
| 앱 요청 전달 | 앱의 HTTP 요청을 게이트웨이가 큐에 넣으면 Celery 워커가 업무 FastAPI로 전달한다. 업무 FastAPI가 Gemini Developer API·Google Maps MCP·Tavily를 호출한다. Redis 7.2는 브로커와 결과 저장소로 사용한다. | [워커 실행](../../README.md#요청-전달-워커) |
| 게스트와 모임 | 게스트 세션 발급·폐기, 모임 생성·초대·참여·탈퇴, 목적 변경, GPS 검증과 고정 기준 위치, 최소 여행 생성 | [모임](../app/meetings/meetings.md) |
| 정보 수집 | YAML 프롬프트로 모델에 도구 선택을 요청한다. `bind_tools()`에 등록된 `search_maps`·`search_web` 중 모델이 선택한 도구만 호출한다. 기준 GPS와 질의는 서버가 구성한다. 웹 후보의 출처·조회 시각을 저장하고 Google Maps 미리보기는 최초 응답에 담는다. 문맥이 바뀐 경우 오래된 결과를 공개하지 않는다. | [그래프 구조](../app/agents/agents.md), [정보 수집 프롬프트](../../src/trip_app/agents/prompts/information.yml) |
| 최종 결정과 타임라인 | 모임 생성자가 후보를 확정하면 결정과 타임라인 기록이 한 트랜잭션에 저장된다. 재전송해도 같은 결정이 한 번만 기록되고, 활성 참여자가 커서로 기록을 조회할 수 있다. | [최종 결정](../app/decisions/decisions.md), [타임라인](../app/timeline/timeline.md) |
| 참여형 게임 | 모임 생성자가 추천으로 라운드를 연다. 참여자가 본인 점수 또는 불참을 제출하면 서버가 집계하고 동점 재경기·재조회·취소를 처리한다. 라운드 결과와 타임라인을 한 트랜잭션에 저장하고 최종 결정에서 해당 라운드를 참조할 수 있다. | [게임 API](../app/games/games.md) |
| 공통 구조 | 정보 수집과 복불복을 별도 LangGraph로 구성했다. `BaseNode.__call__`과 `GraphStatus`를 공유한다. structlog가 그래프명·노드명·상태·소요 시간을 JSON으로 기록하고 원시 입력과 예외 메시지는 제외한다. 앱 예외 정의를 `core/exceptions.py`에 모았다. | [공통 노드](../../src/trip_app/agents/graph/common/base_node.py), [예외](../../src/trip_app/core/exceptions.py), [로깅](../app/core/logger.md) |

## 복불복 그래프 인수인계

1. [게임 서비스](../../src/trip_app/games/service.py)가 모임 행을 잠근 트랜잭션에서 라운드·제출·결과를 저장한다. Alembic `0003_game_rounds`가 게임 테이블과 기존 타임라인·결정의 라운드 참조를 추가한다.
2. [LuckGraph](../../src/trip_app/agents/graph/builder/luck.py)는 요청 트랜잭션에서 읽은 스냅샷으로 `waiting_for_game`, `succeeded`, `tied`, `cancelled`를 반환한다. 앱은 라운드 상태를 다시 조회할 수 있다.
3. 앱 실행 환경은 Supabase Session pooler를 사용한다. 프로젝트 연결값과 CA를 설정한 뒤 담당 환경에 마이그레이션을 적용해야 한다. 로컬 및 CI PostgreSQL 16은 테스트 DB로 사용한다. [Supabase 실행 설정](../../README.md)

## 검증과 남은 범위

- 앱 요청 전달 구조 변경 후 로컬 PostgreSQL 16과 Redis 7.2를 포함해 전체 테스트 **430개**가 통과했다. Redis 통합 테스트는 게이트웨이 → Celery 워커 → 실제 HTTP FastAPI의 요청·응답을 검증했다. Ruff, OpenAPI 일치 검사, 소스 배포본과 wheel 빌드도 통과했다.
- PR #7의 위 커밋에서 테스트 **416개**가 통과했다. 이 중 **60개**는 실제 로컬 PostgreSQL 통합 테스트다. GitHub CI, Ruff 린트·포맷, OpenAPI 일치 검사, 소스 배포본과 wheel 빌드도 통과했다.
- 복불복의 사용자 입력 대기·결과 재조회·동점·무효화는 게임 서비스 테스트 더블로 검증했다. Google Maps MCP·Tavily는 모의 HTTP로 검증했다. 실제 Gemini Developer API·Google Maps MCP·Tavily 호출과 Supabase 연결은 미검증 상태다.
- 백엔드의 다음 범위는 앱 연동과 실제 기기 GPS·재접속 검증, 사진, 계정 복구, 대화 문맥·체크포인트다. 실제 Supabase 프로젝트 연결과 DDL 적용은 남아 있다.

서버 실행과 환경 설정은 [루트 README](../../README.md), 로컬 PostgreSQL 통합 테스트는 [백엔드 검증 가이드](../guides/backend-validation.md)를 따른다. 업무 스키마와 전용 마이그레이션 연결을 설정한 뒤 `uv run --locked alembic upgrade head --sql`로 SQL을 확인하고 별도 배포 단계에서 `uv run --locked alembic upgrade head`를 적용한다.
