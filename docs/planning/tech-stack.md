# 기술 스택

- 작성일·공식 문서 확인일: 2026-12-04
- 상태: FastAPI·Python, Supabase PostgreSQL, LangGraph 직접 제어, 도메인 구조와 비동기 LLM 풀 확정 / 나머지 MVP 권장안 / FastAPI 기반·LLM 풀·업무 DB·Alembic 환경 구현 / 업무 기능·외부 연결 구현 전
- 적용 기준: [MVP 요구사항 F01~F20](./mvp.md)

**React Native·Expo 앱 + FastAPI·Python 백엔드 + Supabase PostgreSQL·SQLAlchemy + WebSocket + LangGraph Python 에이전트**를 MVP 구성으로 정리한다. FastAPI·Supabase DB·LangGraph 직접 제어는 사용자 요청에 따른 확정 선택이며, SQLAlchemy·asyncpg·Alembic은 업무 DB 기반에 적용했으며 앱 프레임워크 등 나머지는 MVP 권장안이다. 권장 구성에서 앱은 TypeScript, 백엔드와 에이전트는 Python으로 작성하고 OpenAPI·JSON Schema로 계약을 연결한다.

각자 기기 참여, 앱과 FastAPI 백엔드 통신, GPS 필수, LangGraph로 상태·노드·분기를 직접 제어하며 Google Maps MCP·인터넷 검색 tool을 사용하는 방식은 확정 요구사항이다. 백엔드는 `api`에서 버전·도메인 router 등록을 관리하고 엔드포인트는 각 도메인의 `routers.py`에 둔다. LLM 클라이언트는 FastAPI 앱 수명에 맞춘 풀로 관리하고 외부 I/O는 비동기로 처리한다. FastAPI·Uvicorn·Pydantic Settings·표준 JSON logging·공급자 중립 비동기 LLM 풀·SQLAlchemy asyncio·asyncpg·Alembic 환경을 구현했고, pytest·HTTPX 2·Ruff로 검증한다. 게스트 인증·모임 참여·최소 여행 생성, LangGraph 추천·최종 결정·타임라인도 구현했다. Google Maps MCP·Tavily 어댑터는 모의 HTTP로 검증했다. 게임은 내부 스냅샷 계약까지 구현했다. [실행·검증 안내](../../README.md)를 따른다.

## 구성표

| 영역 | 권장 기술 | 담당 역할과 선택 이유 |
| --- | --- | --- |
| 언어·런타임 | 앱 TypeScript, 백엔드·에이전트 Python | 앱과 서버를 각 생태계에 맞춰 구성하고 계약은 스키마로 공유 |
| 모바일 앱 | React Native + Expo | Android·iOS 앱을 공통 코드로 개발하는 방향. 화면 이동·초대 링크는 [Expo Router](https://docs.expo.dev/router/introduction/) 사용 |
| GPS | [expo-location](https://docs.expo.dev/versions/latest/sdk/location/) | 전경 위치 권한, 위치 서비스 상태, 현재 좌표·정확도·시각 확인 |
| 기기 내 세션 보관 | [expo-secure-store](https://docs.expo.dev/versions/latest/sdk/securestore/) | 백엔드 참여자 세션 토큰을 기기에 보관 |
| 사진 선택·촬영 | [expo-image-picker](https://docs.expo.dev/versions/latest/sdk/imagepicker/) | 기기의 시스템 사진 선택 화면·카메라로 타임라인에 첨부할 사진을 선택 |
| 백엔드 | [FastAPI](https://fastapi.tiangolo.com/features/) + Python | 확정 선택. 모임·권한·GPS·게임·추천을 라우터와 서비스로 나누고 Pydantic으로 입력·출력 검증 |
| 서버 실행 | Uvicorn | FastAPI ASGI 앱의 HTTP·WebSocket 요청 처리. [FastAPI 서버 실행 안내](https://fastapi.tiangolo.com/deployment/manually/) |
| 앱·서버 통신 | HTTPS REST + [WebSocket](https://fastapi.tiangolo.com/advanced/websockets/) | REST로 상태 조회·명령을 처리하고 WebSocket으로 모임 상태 변경·추천 진행·결과를 전달 |
| 데이터베이스·ORM | [Supabase PostgreSQL](https://supabase.com/docs/guides/database/connecting-to-postgres) + [SQLAlchemy asyncio](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html) + asyncpg | DB 제공자 확정, ORM·드라이버 기반 구현. 무료 플랜 공유 풀러의 session 모드와 앱 풀 비활성 초기안. DB 제약·트랜잭션으로 중복 처리 |
| 사진 파일 저장 | 비공개 S3 또는 S3 API 호환 객체 스토리지 | 파일·썸네일을 보관하고 서버 권한 확인 후 한시적 접근 제공. [S3 서명 URL](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html) 사용을 권장하며 실제 제공자·지원 기능은 미정 |
| DB 마이그레이션 | [Alembic](https://alembic.sqlalchemy.org/en/latest/tutorial.html) | SQLAlchemy 모델과 함께 DB 스키마 변경 이력 관리 |
| 에이전트 실행 | [LangGraph Python](https://docs.langchain.com/oss/python/langgraph/graph-api) | 확정 선택. `StateGraph`의 상태·노드·엣지·조건 분기를 직접 정의하고 모델 호출·도구 실행·재시도를 단계별 제어 |
| LLM 클라이언트 관리 | Gemini Developer API + 비동기 앱 단위 풀 | 업무 FastAPI의 lifespan이 관리하는 풀에서 모델 호출의 동시성·대기·시간을 제한한다. 모델 이름은 환경에서 지정한다. |
| 앱 요청 전달 | HTTP 게이트웨이 + Celery + Redis 7.2 | Celery 워커가 앱 요청을 업무 FastAPI로 전달한다. [요청 전달 워커](../../README.md#요청-전달-워커) |
| 실행 상태 저장 | [langgraph-checkpoint-postgres](https://docs.langchain.com/oss/python/langgraph/add-memory) + psycopg | Supabase PostgreSQL의 별도 체크포인트 스키마. 초기 실행별 비동기 연결, 필요 시 별도 풀 선택. 업무 세션과 구분 |
| MCP 클라이언트 | [FastMCP Client](https://gofastmcp.com/docs/clients/client) | 범용 MCP 연결이 필요할 때 검토할 권장안. 현재 Google Maps 어댑터는 공식 Streamable HTTP 엔드포인트에 직접 호출 |
| Google Maps MCP | [Maps Experience agent tools](https://developers.google.com/maps/ai/maps-experience-agent-tools) | Google 공식 MCP 서비스를 우선 검증해 장소·위치·경로 정보를 확보 |
| 인터넷 검색 tool | [Tavily Search API](https://docs.tavily.com/documentation/api-reference/endpoint/search) | 웹 검색 결과의 URL·내용을 받아 공식 안내와 이용 조건 보완. 서버의 에이전트 도구로 감싸서 사용 |
| API 계약 | FastAPI OpenAPI + Pydantic·JSON Schema | REST 명세에서 앱용 TypeScript 타입을 생성하고 WebSocket 이벤트도 별도 스키마로 관리. [FastAPI 기능](https://fastapi.tiangolo.com/features/) |
| 의존성·저장소 관리 | [pnpm workspace](https://pnpm.io/workspaces) + [uv](https://docs.astral.sh/uv/) | 한 저장소에서 앱·계약의 JS 의존성은 pnpm, Python 백엔드 의존성은 uv로 관리 |
| 검증 | [pytest·HTTPX 기반 비동기 API 테스트](https://fastapi.tiangolo.com/advanced/async-tests/) + WebSocket·실제 기기 검증 | 게임·권한·API·동기화를 자동 검증하고 GPS·재접속은 여러 실제 기기에서 확인 |
| 빌드·운영 | Expo Build(EAS CLI), Docker·Compose, GitHub Actions | [앱 빌드·내부 배포](https://docs.expo.dev/build/introduction/), 백엔드 컨테이너·로컬 DB 실행, CI 검사 |

추천 LLM 제공자는 Gemini Developer API를 사용한다. 함수 호출을 지원하는 모델을 `RECOMMENDATION_MODEL`로 지정한다. 출시할 모델은 한국어 목적 해석, 근거를 유지한 구조화 출력, 응답 시간·비용을 실제 노드 시나리오에서 검증해 선택한다.

## 앱과 백엔드 구조

```mermaid
flowchart LR
    A[React Native · Expo 앱 A] <-->|HTTPS REST / WebSocket| S[FastAPI · Python 백엔드]
    B[React Native · Expo 앱 B] <-->|HTTPS REST / WebSocket| S
    A --> GA[expo-location · 기기 GPS]
    B --> GB[expo-location · 기기 GPS]
    S --> P[SQLAlchemy · asyncpg]
    P --> DB[(Supabase PostgreSQL)]
    S --> O[비공개 사진 객체 스토리지]
    S --> E[LangGraph Python · 직접 정의한 그래프]
    E <-->|MCP · Streamable HTTP| M[Google Maps MCP]
    E <-->|검색 API| W[Tavily Search]
```

초기에는 하나의 FastAPI 서비스 안에 모임·게임·추천 모듈을 둔다. 게임 집계는 서버의 Python 계산 로직이 담당하고, 에이전트는 정보 수집·후보 구성·설명을 담당한다. 모임과 게임의 복구 기준은 PostgreSQL에 저장한 상태다.

DB·도구 호출은 비동기 처리를 기본으로 구성하고, 요청·작업마다 DB 세션을 분리한다. 동시 작업 사이에서 같은 SQLAlchemy `AsyncSession`을 공유하지 않는다. [SQLAlchemy 비동기 세션](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html)

DB는 Supabase가 관리하는 PostgreSQL을 사용하며, 앱은 기존대로 FastAPI를 통해 접근한다. 무료 플랜에서도 공유 풀러의 session 모드를 사용할 수 있다. 초기에는 `DB_CONNECTION_MODE=session`, `DB_POOL_MODE=null`을 기준으로 하고 필요 시 앱 연결 재사용을 설정으로 켠다. 요청별 ORM 세션·서버 측 풀러·앱 연결 풀은 서로 다른 개념이다. 연결 한도·실제 수치·리전은 프로젝트 확인 후 정한다. [DB 연결 설계](../app/core/database.md)

DB URL·스키마·TLS·연결 재사용 여부·연결 수·timeout·마이그레이션·체크포인트 설정은 [core/config](../app/core/config.md#supabase-db-설정)로 모으고 `core/database.py`가 검증된 설정으로 자원을 조립한다. Supabase Dashboard의 서버 한도는 앱 설정과 별개로 관리한다. Supabase Auth·Storage·Realtime은 이번 DB 변경만으로 채택하지 않는다.

LLM 풀은 `main.py`의 lifespan에서 생성·종료하고 `dependencies`를 통해 서비스·그래프에 주입한다. FastAPI가 LLM 전용 풀을 자동 제공하는 것이 아니라 앱에서 클라이언트와 호출 슬롯을 관리한다. 실제 LLM 노드가 호출 동안만 사용권을 대여하고 비동기 호출을 `await`하며, 요청마다 클라이언트를 만들거나 공유 객체에 대화 상태를 넣지 않는다. 성공·실패·취소·스트림 종료 뒤에는 사용권을 반환한다. 풀은 worker별로 존재하며 DB 연결 풀·세션·체크포인트와 별도로 관리한다. [클라이언트 풀 설계](../app/core/client.md)

## GPS 구현 기준

`expo-location`의 전경 권한 요청, 위치 서비스 상태 확인, 현재 위치 조회 기능을 사용한다. 좌표와 함께 수집 시각·정확도를 확인해 백엔드에 전달하고, 권한 거절·서비스 꺼짐·수신 실패·부정확하거나 오래된 위치는 구분해 처리한다. [Expo Location 공식 문서](https://docs.expo.dev/versions/latest/sdk/location/)

GPS 필수 요구는 **실제 기기의 위치 서비스를 통한 유효한 현재 위치 획득**으로 구현한다. OS 위치 서비스는 GPS와 네트워크 등을 함께 활용할 수 있으므로, 좌표 수신만으로 GPS 센서 단독 측위나 위변조 방지를 보장하지 않는다. 고정밀 요청과 플랫폼별 권한·제공자 상태를 실제 Android·iOS 기기에서 검증한다. [위치 옵션·제공자 상태](https://docs.expo.dev/versions/latest/sdk/location/)

유효 위치가 없으면 해당 참여자의 위치 기반 진행을 제한하고 복구를 안내한다. 수동 지역 입력으로 대체하지 않는다. 위치 유효 시간·허용 정확도·조회 제한 시간은 현장 테스트 후 정한다. 백그라운드 상시 위치 수집은 초기 구현 범위에 넣지 않는다.

기존 대화·타임라인·사진 열람은 현재 GPS 준비 여부와 분리한다. GPS가 없더라도 유효한 인증·기록 접근 권한이 있으면 저장된 기록을 볼 수 있으며, 새 위치 기반 추천·라운드 진입에는 다시 유효 위치를 확인한다.

## 통신과 게임 동기화

1. REST로 모임 생성·접속·목적 선택·GPS 갱신·게임 제출·결정 확인을 요청한다. 서버는 참여자 세션과 모임 권한을 검증한다.
2. 상태 변경은 DB에 저장한 후 확인 응답과 WebSocket 이벤트를 보낸다. 이벤트에는 모임·라운드 식별자와 상태 버전을 포함한다.
3. 앱은 서버 확인 전에는 제출·결정 완료로 표시하지 않는다. 버전이 뒤처지거나 재접속하면 REST로 최신 모임 상태를 다시 받는다.
4. 제출은 `(roundId, participantId)` 유일성, 요청 식별자, 라운드 상태·버전 검증을 함께 적용한다. 같은 요청의 재시도와 서로 다른 입력의 충돌을 구분한다.
5. 라운드 완료·집계도 트랜잭션과 상태 전이 검증으로 한 번만 확정한다. 외부 도구·LLM 호출은 게임 DB 트랜잭션 밖에서 처리한다.

앱의 WebSocket 클라이언트와 FastAPI WebSocket 엔드포인트를 연결한다. 모임별 연결 관리·세션 권한·연결 종료·재연결·최신 상태 재조회는 앱과 백엔드에서 구현한다. 초기에는 연결 목록을 한 서버 프로세스에서 관리하고 서버 재시작 시 앱이 다시 접속해 DB 상태를 복원한다. [FastAPI WebSocket 안내](https://fastapi.tiangolo.com/advanced/websockets/)

REST 요청·응답은 FastAPI OpenAPI를 기준으로 앱 타입을 생성한다. WebSocket 이벤트는 Pydantic 모델에서 별도 JSON Schema를 내보내 앱 타입과 연결한다. REST OpenAPI가 실시간 이벤트 계약까지 자동 생성한다고 가정하지 않으며, CI에서 계약 변경과 생성 타입의 일치를 확인한다.

## 에이전트와 도구 연결

- LangGraph `StateGraph`로 상태·노드·엣지·조건 분기를 직접 정의하고 컴파일한다. LLM 호출과 지도·검색 실행도 별도 노드 함수로 구현한다. 노드 구성과 재조회·질문·종료 경로는 [어시스턴트 실행 설계](./assistant-and-data.md#langgraph-실행-설계)를 따른다. [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)
- 모델 SDK나 LangChain의 모델·메시지 유틸리티는 필요에 따라 사용할 수 있다. 실행 순서·도구 허용 범위·반복 횟수·결과 공개 여부는 직접 작성한 그래프와 Python 로직에서 제어한다.
- MCP 호출은 FastMCP Client를 권장한다. 비동기 컨텍스트 매니저로 연결 수명을 관리하고 도구 호출을 `await`한다. 지도 조회 노드에서 필요한 도구와 검증된 인자를 명시해 호출하고 응답을 그래프 상태에 기록한다. MCP 연결과 LLM 호출 풀은 별도 자원이다. [FastMCP Client](https://gofastmcp.com/docs/clients/client)
- Google 공식 서비스의 현재 이름은 **Maps Experience agent tools**, 이전 이름은 Maps Grounding Lite다. MCP의 Streamable HTTP 연결을 제공한다. 이 MCP는 백엔드에서 호출한다. [Google 공식 문서](https://developers.google.com/maps/ai/maps-experience-agent-tools)
- Tavily Search 응답을 별도 검색 도구로 제공한다. 검색 요약·원문 출처를 후보별로 연결하고, 모델이 작성한 문장을 운영·가격 정보의 근거로 삼지 않는다.
- 추천 요청 식별자와 진행·성공·부분 실패·실패 상태를 서버에 저장하고 앱에 전달한다. 도구 호출·재시도·응답 시간의 상한과 서버 재시작 시 복구 방식을 초기 연동 검증에서 정한다.
- 모델·지도·검색 자격 증명은 백엔드에서 관리한다. 앱에 외부 서비스 비밀 키를 포함하지 않는다.
- Google MCP의 초기 검증은 장소·경로 정보를 중심으로 한다. 실제 지역의 정보 품질, 사용 한도·비용, 출처 표시·저장 조건을 확인한다. 경로 결과와 외부 지도 앱의 길찾기 실행은 구분한다.
- 대화·추천·반응·문맥 요약은 업무 DB에 영속 저장하고 다음 요청에서 문맥 구성 노드가 읽는다. 같은 대화는 같은 그래프 스레드로 이어 가되 요청·실행 ID를 구분하고, 해당 대화의 실행을 직렬화한다. [에이전트 히스토리 설계](./agent-history.md)
- 실행 복구는 PostgreSQL 기반 LangGraph checkpointer를 권장한다. 체크포인트와 대화 UI·추천·게임 업무 데이터를 구분하고, 복구 시 도구 재호출·응답·타임라인 중복 생성을 방지한다. [LangGraph 상태 저장](https://docs.langchain.com/oss/python/langgraph/persistence)

## 참여자 세션과 저장

MVP의 모임 참여는 백엔드가 발급하는 게스트 세션을 권장한다. 앱은 토큰을 SecureStore에 보관하고 서버는 만료·폐기·모임별 권한을 관리한다. 모임 초대 코드와 본인 인증용 세션은 별개로 다룬다. 여행 후 기록·사진을 다시 열 수 있도록 계정 연결 또는 별도 인증·복구 수단을 출시 전에 정하며, 게스트 세션 만료를 기록 삭제로 처리하지 않는다.

모임·게임·결정·코스·타임라인·사진 메타데이터와 에이전트 대화·추천·반응·요약은 Supabase PostgreSQL, 사진 파일과 썸네일은 제공자 미정의 비공개 객체 스토리지에 저장한다. 앱 캐시는 읽기와 화면 복원 용도로 사용한다. 대화·도구 로그·요약·체크포인트의 보관·삭제 정책을 구분하고, 모델에는 필요한 문맥만 전달한다. 분석 이벤트에 정밀 GPS·대화 원문을 기본 포함하지 않는다.

## 사진 업로드와 타임라인 반영

1. 앱이 FastAPI에 기록 식별자와 업로드할 사진 정보를 보낸다. 서버는 참여자·모임·기록 권한과 허용 한도를 검증한다.
2. 서버가 업로드 식별자·임시 객체 키와 짧은 유효 기간의 업로드 URL을 발급한다. 앱은 해당 URL로 사진을 스토리지에 전송하고 서버에 완료 확인을 요청한다.
3. 서버는 실제 파일의 형식·크기·이미지 디코딩·소유권을 검증하고 최종 객체·썸네일을 준비한다. 표시 준비가 끝나야 DB 상태를 사용 가능으로 바꾸고 기록에 연결한다.
4. 기록·사진 상태 변경을 WebSocket으로 전달한다. 재시도는 같은 업로드 식별자로 확인하고, 일부 실패가 성공한 사진을 중복 생성하거나 제거하지 않게 한다.
5. 열람은 권한 확인 후 짧은 유효 기간의 URL 등으로 제공한다. 삭제 시 DB·파일·썸네일을 정리하고 미완료 임시 파일도 보관 기한 뒤 정리한다.

서명 URL은 만료 전 재사용될 수 있으므로 업로드는 임시 객체로 제한하고, 검증된 표시용 파일은 별도 최종 키로 관리한다. 객체 스토리지 영구 자격 증명을 앱에 전달하지 않는다. S3 호환 서비스를 선택한다면 서명·권한·삭제 기능의 차이를 실제로 확인한다. [Amazon S3 업로드 URL 동작](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html)

사진 형식·용량·장수, HEIC 처리, 압축·원본 보관, 썸네일 생성·EXIF 공개 범위는 초기 기기 검증에서 정한다. 사진 자동 AI 분석은 이번 범위에 포함하지 않는다. 제품 규칙은 [여행 타임라인과 사진](../product/timeline.md)을 따른다.

## 백엔드 구조 기준

Python 요구 조건은 `>=3.12`이며 기존 `src/trip_app` 안에 서버 기반을 구현했다. 런타임은 FastAPI·Uvicorn·Pydantic Settings·SQLAlchemy asyncio·asyncpg·Alembic, 개발 의존성은 pytest·pytest-asyncio·HTTPX 2·Ruff다. 범위는 `pyproject.toml`, 검증한 정확한 버전은 `uv.lock`에 기록한다. SQLAlchemy·asyncpg·Alembic은 의존성과 기반을 구현했고 실제 로컬 PostgreSQL로 검증했다. 게스트·모임·참여·초대·최소 여행 업무 테이블도 구현했다. 실제 Supabase 연결·LangGraph·게임·기록 저장은 아직 없다. 아래는 전체 구조 기준으로 미래의 업무 파일도 포함한다.

```text
src/trip_app/
  main.py             # 앱 생성·lifespan·라우터 연결
  api/                # API 버전·도메인 router 등록
  core/               # 설정·Supabase DB 연결·로그·비동기 LLM 풀
  dependencies/       # 인증·DB 세션·앱 자원·서비스 주입
  users/              # 사용자 schemas·models·repository·service
  meetings/           # 모임·참여·목적·GPS 상태
  trips/              # 여행 식별·표시 정보·보관 범위
  games/              # 게임 schemas·models·repository·service
  decisions/          # 최종 선택·변경 이력
  timeline/           # 활동·자유·게임·결정 사건
  photos/             # 사진 업로드·메타데이터·파일 접근
  agents/             # LangGraph 상태·노드·실행·문맥·체크포인트 복구
  histories/          # 대화·추천·반응·실행·도구 이력·요약 저장
  utils/              # 도메인에 종속되지 않는 공통 함수
docs/app/             # 위 폴더와 도메인의 설계 문서
```

각 폴더의 책임·의존 관계는 [백엔드 구조](../app/README.md)를 기준으로 삼는다. 도메인의 `routers.py`를 API 버전 router에서 등록한다. LangGraph 상태·노드·분기·실행·문맥 구성은 `agents`, 업무 히스토리는 `histories`, 여행 기록은 `trips`·`timeline`·`photos`로 구분한다. 게임 결과·최종 선택의 원본은 `games`·`decisions`가 소유하며 타임라인에는 연결된 사건을 저장한다. 그래프와 공통 LLM 풀의 책임을 구분한다.

Alembic 환경은 루트 `alembic.ini`·`migrations/`이며 초기 0001_participation revision이 있다. 모바일 앱·계약 생성물 경로는 도입 시 정한다. 이전 `apps/api/app` 분리 제안보다 현재 `src/trip_app` 구조와 사용자 지정 도메인 구성을 우선하며, 이 문서 변경으로 기존 코드를 이동하지 않는다.

## 초기 운영과 도입 순서

- 개발은 운영과 분리한 Supabase 개발 프로젝트에 설정으로 연결하는 안을 기준으로 한다. 로컬 Supabase 환경은 필요 시 별도 도입하며, 단독 PostgreSQL Compose 구성을 필수로 전제하지 않는다. 서버 실행 설정은 [루트 README](../../README.md)에 있으며 실제 개발 DB 연결·모바일 앱은 아직 없다.
- 초기 배포는 장기 연결을 지원하는 환경에서 FastAPI·Uvicorn 단일 프로세스(1 worker)와 Supabase PostgreSQL을 사용한다. Supabase 무료 플랜의 실제 연결 한도·휴면·백업 정책과 응답 지연을 확인해 운영 범위를 정하고 호스팅·리전·비밀 관리 방식은 별도로 결정한다.
- 여러 worker·인스턴스로 확장하기 전에는 프로세스 간 모임 이벤트 전달 구조를 설계한다. Redis 등 공유 전달 계층과 별도 추천 작업 큐는 실행·복구 요구를 측정해 도입 범위를 정한다.
- CI는 앱의 TypeScript 검사·린트·빌드와 백엔드의 Python 검사·pytest·DB 마이그레이션 검증, 계약 생성 검사를 구성한다. GPS·앱 권한·통신 복구는 실제 기기 검증을 병행한다.

구현 순서는 **Expo GPS 검증 → FastAPI·DB·세션 → 여러 기기의 모임·제출 동기화 → LangGraph·지도·검색 연동 → 게임 결과 타임라인 저장 → 활동 기록·사진 업로드·여행 후 재접근**을 권장한다.

## 구현 전에 정할 항목

| 항목 | 현재 상태 | 확인 기준 |
| --- | --- | --- |
| 첫 지원 OS와 배포 방식 | 미정 | 테스트 기기·출시 대상, Android·iOS GPS·권한·초대 동작 |
| LLM 제공자·모델 | Gemini Developer API 사용, 모델은 환경에서 지정 | 한국어 목적 해석·질의 구성·근거 있는 구조화 출력·지연·비용 |
| Google 공식 MCP·Tavily 실제 적용 | 권장안 | 지역 정보 품질, 자격 증명, 이용 조건과 예산 |
| 위치 기준과 갱신 정책 | 미정 | 정확도·최신성·수신 실패와 배터리 사용 |
| 호스팅·DB 운영 | DB는 Supabase 확정, 운영값 미정 | 무료 플랜 실제 한도, session 연결·TLS·리전·호스팅·백업과 복구 |
| 사진 스토리지·처리 | 비공개 객체 스토리지 권장, 제공자 미정 | 업로드·열람·저장 비용, 형식·품질·한도·썸네일·삭제 정책 |
| 여행 후 인증·기록 복구 | 출시 전 필수 결정 | 게스트 세션 만료·기기 변경 후 타임라인·사진에 다시 접근할 수 있는 수단 |
| 히스토리·문맥 정책 | 기능은 필수, 세부 기준 미정 | 최근 메시지·요약 범위, 입력 길이, 로그·체크포인트 보관·삭제와 문맥 갱신 |
| 서비스 의존성 버전·실행 명령 | 기반 적용 완료 | `pyproject.toml`·`uv.lock`·[실행 안내](../../README.md), 외부 SDK·DB 의존성은 후속 검증 |
