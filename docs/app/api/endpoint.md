# Endpoint 설계

이 문서는 앱과 FastAPI 백엔드 사이의 핵심 REST·WebSocket 계약 초안이며, 모든 MVP 동작의 API 목록이 확정된 명세는 아니다. **게스트 인증, 모임·참여, 추천, 최종 결정과 결정 타임라인을 구현했다.** 상태 확인은 `GET /api/v1/health/live`와 `GET /api/v1/health/ready`이며 [실행 안내](../../../README.md)에서 준비 상태의 의미를 구분한다. 경로·상태 이름·필드와 세부 권한은 구현할 때 스키마로 확정하고 문서와 함께 갱신한다. 표에 없는 요구사항도 MVP 범위에서 제외된 것으로 해석하지 않는다.

라우팅과 책임 분리는 [API 구조](./api.md)를 따른다. 공통 prefix는 `/api/v1`을 제안하며 아래 표에서는 생략한다. 서버 발급 게스트 Bearer 세션을 사용한다. 계정 로그인·계정 연결·세션 상실 후 복구는 아직 구현하지 않았다.

## 구현된 상태 확인 계약

`GET /api/v1/health/live`는 `{"status":"ok"}`를 반환한다. `GET /api/v1/health/ready`의 기본 모드 성공 응답은 `{"status":"ready","llm":"unconfigured","database":"unconfigured"}`다. LLM은 factory 주입 시 configured, 미주입 시 unconfigured이며, database의 connected는 이번 SELECT 연결 확인 성공이다. DB 없는 명시적 기반 모드는 unconfigured로 유지한다. 활성 DB의 시작 연결 실패는 앱 시작 실패다.

오류는 `{"error":{"code":"...","message":"...","request_id":"..."}}` 형식을 사용한다. DB 미설정·종료·연결 실패는 503의 `database_not_configured`·`database_closed`·`database_unavailable`, 연결 사용권/queue 대기는 504의 `database_acquire_timeout`, 명령·SQL·잠금 timeout은 504의 `database_command_timeout`으로 반환한다. readiness에서 DB 장애도 같은 계약을 따른다. DB DSN·SQL·바인딩·드라이버 오류 원문은 노출하지 않는다.

## 요청과 응답의 공통 기준

- 작성자는 서버가 검증한 세션에서 정한다. 경로의 `meeting_id`·`conversation_id`·`round_id`·`event_id`가 해당 참여자의 접근 범위에 속하는지 확인한다.
- 활동 목적은 식당·카페·놀거리·관광·아무거나·직접 입력을 구분한다. 실제 enum과 요청 필드는 앱·서비스 스키마에서 함께 확정한다.
- GPS 갱신은 좌표·측정 시각·정확도를 받고 최신성·사용 가능 여부를 검증한다. 서버는 앱의 권한 화면을 대신 확인할 수 없으므로 앱은 권한·위치 서비스·GPS 획득을 필수로 처리하고 서버는 유효 위치가 없는 위치 기반 진행을 거절한다. 임의 지역 입력으로 대체하지 않는다.
- 과거 타임라인·사진·대화 열람은 새 위치 기반 추천과 구분한다. 기록을 열람할 때 새 GPS를 모든 요청의 필수 입력으로 강제하지 않는다.
- 생성·제출·추천 접수 등 재전송 가능한 쓰기는 요청 식별자와 서버의 중복 처리 계약을 둔다. 같은 키를 다른 본문으로 재사용하면 충돌로 처리한다. 키의 전달 위치와 보존 시간은 구현 시 확정한다.
- 수정·라운드 제출·결정에는 대상 상태 버전을 검증한다. 이전 후보나 종료된 라운드의 요청이 최신 상태를 덮어쓰지 않게 한다.
- 목록은 cursor와 조회 개수 제한을 사용한다. 시각은 UTC 기반의 시간대 정보가 포함된 형식으로 전달하고 타임라인에는 여행 표시 시간대를 함께 제공한다.
- 오류 응답에는 안정적인 `code`, 사용자에게 표시할 `message`, 추적용 `request_id`를 제안한다. 세션 토큰·원시 GPS·내부 traceback·원시 도구 응답을 오류 본문에 넣지 않는다.

상태 코드는 생성 `201`, 조회·갱신 `200`, 본문 없는 삭제 `204`, 장기 실행 접수 `202`를 기본안으로 둔다. 인증 실패 `401`, 권한 부족 `403`, 대상 없음 `404`, 상태·버전 충돌 `409`, 입력 오류 `422`, 처리 한도 초과 `429`, 일시적인 의존 서비스 장애 `503` 등을 계약에 맞게 구분한다.

## 구현된 게스트·모임 계약

| 메서드 | `/api/v1` 아래 경로 | 계약 |
| --- | --- | --- |
| POST | `/users/sessions` | `{display_name}`으로 게스트와 세션 발급, 201의 access_token·token_type·expires_at·user 반환 |
| GET | `/users/me` | Bearer 세션의 본인 id·display_name 조회 |
| DELETE | `/users/sessions/current` | 현재 세션 폐기, 204. 이미 폐기한 토큰의 자기 폐기도 204 |
| POST | `/meetings` | UUID `Idempotency-Key`와 목적·GPS로 모임·생성자 참여·여행 원자 생성, 201 |
| POST | `/meetings/join` | `{invite_token,location}`으로 참여·재참여, 200 |
| GET | `/meetings/{meeting_id}` | 활성 참여자만 모임 최신 상태 조회 |
| POST / DELETE | `/meetings/{meeting_id}/invites` | 생성자만 초대 발급(201)·전체 폐기(204), 재발급은 이전 초대 폐기 |
| PATCH | `/meetings/{meeting_id}/context` | 생성자만 목적·조건 변경. expected_version 필수, 충돌 409 |
| PUT | `/meetings/{meeting_id}/members/me/location` | 본인 GPS 갱신, 200 |
| DELETE | `/meetings/{meeting_id}/members/me` | 참여자 탈퇴, 204. 생성자 탈퇴는 409 |

목적은 `restaurant/cafe/activity/sightseeing/any/custom`이며 기본은 `any`다. `constraints`는 선택 문자열(최대 500자), `custom_purpose`는 직접 입력 목적이다. `location`은 `latitude/longitude/accuracy_meters/measured_at`를 받으며 measured_at에 시간대가 필요하다. GPS는 측정 후 60초 이내·정확도 50m 이하·미래 오차 10초 이내를 개발 기본값으로 검증한다. 생성 시 기준 좌표를 고정하고 이후 본인 GPS 갱신으로 바꾸지 않는다.

생성 키는 사용자별로 유일하며 동일 입력 재시도는 기존 모임을 반환하고 다른 입력이면 409다. 초대 비밀값은 별도 발급 API에서 한 번 반환하므로 모임 생성 재시도 응답에 저장하지 않는다. 토큰·초대는 충분한 난수로 생성해 DB에는 해시를 저장한다. 세션은 기본 30일, 초대는 24시간이며 환경 설정으로 조정한다.

모임 응답은 id·trip_id·owner_id·purpose·constraints·custom_purpose·version·base_location·members·my_location을 포함한다. members에는 user_id·display_name·active·gps_ready만 제공하며 타인의 정밀 GPS는 공개하지 않는다. GPS 유효성은 조회 시에도 계산한다. 인증 실패 401, 권한 실패 403, 유효하지 않은 초대 404, 상태·키 충돌 409, 입력·위치 검증 실패 422를 기존 오류 envelope로 반환한다.

아래 표는 구현된 경로와 후속 API 설계를 함께 담는다. 서버 스키마와 오류 계약은 [OpenAPI JSON](../../../contracts/openapi.json)을 따른다.

## 사용자·모임·위치

| 메서드 | 경로 | 역할 |
| --- | --- | --- |
| `GET` | `/users/me` | 현재 인증된 사용자·참여 주체 정보 조회 |
| `PATCH` | `/users/me` | 표시 이름 등 허용된 본인 정보 수정 |
| `POST` | `/meetings` | 유효 GPS를 확인해 사전 일정 없이 모임 생성, 빈 여행 타임라인 연결 |
| `POST` | `/meetings/join` | 유효 GPS·초대 수단을 검증해 참여. 서버 발급 초대 토큰 검증 |
| `GET` | `/meetings/{meeting_id}` | 모임·참여자·현재 목적·게임·결정의 최신 상태 조회 |
| `DELETE` | `/meetings/{meeting_id}/members/me` | 본인 모임 탈퇴. 탈퇴 이후 기록 접근은 권한 정책에 따름 |
| `PATCH` | `/meetings/{meeting_id}/context` | 현재 찾을 목적·명시적 조건 변경 및 조건 버전 갱신 |
| `PUT` | `/meetings/{meeting_id}/members/me/location` | 본인 기기의 GPS 갱신 및 유효성 상태 반영 |

모임 생성·접속은 앱의 GPS 확인 이후 진행한다. 초기 GPS는 생성·참여 요청의 location에서 전달하고, 모임 생성 이후 갱신은 위 위치 endpoint를 사용한다. 추천·게임 등 위치 기반 진행 시에도 참여자의 유효 GPS를 다시 확인한다. 목적 변경은 생성자만 허용하고 생성 당시 위치를 기준 좌표로 유지한다. 전체 참여자의 정밀 좌표를 조회 응답에 기본 노출하지 않는다.

## 대화·에이전트 실행·추천

현재 추천 시작과 조회는 모임에 직접 연결된다. 시작은 UUID `Idempotency-Key`와 유효한 요청자 GPS가 필요하고 `201`을 반환한다. 여기에 포함된 지도 미리보기는 최초 응답에서만 제공한다. 대화, 별도 실행 상태·취소, 추천 반응은 후속 계약이다.

| 메서드 | 경로 | 역할 |
| --- | --- | --- |
| `GET` | `/meetings/{meeting_id}/conversations` | 접근 가능한 대화 목록 조회. 초기에는 모임별 공유 대화 하나를 기본안으로 둠 |
| `GET` | `/meetings/{meeting_id}/conversations/{conversation_id}/messages` | cursor 기준 대화·작성자·처리 상태·추천 연결 조회 |
| `POST` | `/meetings/{meeting_id}/conversations/{conversation_id}/messages` | 사용자 메시지 저장·추천/추가 질문 실행 접수, `202` 반환 |
| `GET` | `/meetings/{meeting_id}/runs/{run_id}` | 실행의 대기·진행·성공·실패·취소와 공개 결과 조회 |
| `POST` | `/meetings/{meeting_id}/runs/{run_id}/cancel` | 권한 있는 요청의 취소 접수. 이미 완료된 실행과 구분 |
| `POST` | `/meetings/{meeting_id}/recommendations` | 모임 목적과 기준 위치로 추천 실행 및 저장 |
| `GET` | `/meetings/{meeting_id}/recommendations/{run_id}` | 후보 순서·목적·근거·확인 시점 스냅샷 조회 |
| `POST` | `/meetings/{meeting_id}/recommendations/{recommendation_id}/reactions` | 수용·거절·교체 요청 등 작성자의 실제 반응 기록 |

메시지 접수 응답은 `request_id`, `message_id`, `run_id`, 상태 조회 경로를 포함하는 안이다. `202`는 요청이 저장·접수되었다는 뜻이며 추천 완료를 뜻하지 않는다. 상태를 저장한 뒤 실행하고, 서버 재시작 뒤 조회·복구할 수 있어야 한다. 일반 후속 메시지는 대화 순서대로 실행하고 목적 변경·명시적 취소는 진행 중 실행의 공개 여부에 반영한다.

`conversation_id`는 논리적 대화, `run_id`는 실행 한 번의 식별자다. LangGraph `thread_id`와 체크포인트는 서버가 연결·검증하며 앱에 임의 스레드 조회·실행 권한을 주지 않는다. 원시 도구 로그·체크포인트를 위 사용자용 조회 API로 그대로 반환하지 않는다. [에이전트 히스토리 정책](../../planning/agent-history.md)

대화 삭제는 관련 요약·캐시·체크포인트·진행 중 실행에 반영해야 한다. 작성자별 삭제와 모임 전체 삭제 권한이 아직 미정이므로 삭제 endpoint의 구체 경로·범위는 이 표에서 확정하지 않는다.

## 게임·최종 결정

| 메서드 | 경로 | 역할 |
| --- | --- | --- |
| `POST` | `/meetings/{meeting_id}/games` | 추천 후보 스냅샷과 규칙을 연결해 게임 생성 |
| `GET` | `/meetings/{meeting_id}/games/{game_id}` | 게임·현재 라운드·참여·마감 상태 조회 |
| `POST` | `/meetings/{meeting_id}/games/{game_id}/rounds` | 재게임·동점 추가 라운드 생성, 이전 결과 보존 |
| `POST` | `/meetings/{meeting_id}/games/{game_id}/rounds/{round_id}/submissions` | 인증된 본인의 실제 게임 입력 제출 |
| `GET` | `/meetings/{meeting_id}/games/{game_id}/rounds/{round_id}/result` | 서버 집계 결과와 연결된 타임라인 기록 조회 |
| `POST` | `/meetings/{meeting_id}/decisions` | 모임 생성자가 기사·장소 원문을 확인한 뒤 `{run_id, candidate_id}`로 선택 확정 |
| `GET` | `/meetings/{meeting_id}/decisions/{decision_id}` | 활성 참여자가 확정된 결정과 원본 추천 후보 참조 조회 |

서비스가 라운드 마감·실제 제출을 확인하고 결과와 타임라인을 중복 없이 저장한다. 앱이 임의 승자·점수·참여자 수를 제출해 결과를 확정하는 endpoint는 두지 않는다. 제출 공개 시점·수정 허용 여부·게임 진행 권한은 [게임 도메인](../games/games.md), 결정 변경 계약은 [결정 도메인](../decisions/decisions.md)에서 구체화한다.

## 여행 타임라인·사진

| 메서드 | 경로 | 역할 |
| --- | --- | --- |
| `GET` | `/trips` | 접근 가능한 현재·과거 여행 목록 조회 |
| `GET` | `/trips/{trip_id}/timeline` | 활성 참여자가 최종 결정 기록을 `cursor`와 `limit`으로 조회 |
| `POST` | `/trips/{trip_id}/events` | 실제 활동·자유 기록 생성 |
| `GET` | `/trips/{trip_id}/events/{event_id}` | 기록 상세·게임·결정·사진 연결 조회 |
| `PATCH` | `/trips/{trip_id}/events/{event_id}` | 권한 있는 활동·자유 기록의 시각·메모 수정 |
| `DELETE` | `/trips/{trip_id}/events/{event_id}` | 권한 있는 사용자 작성 기록 삭제 접수 |
| `POST` | `/trips/{trip_id}/events/{event_id}/photos/uploads` | 사진 업로드 준비, 제한된 임시 업로드 정보 발급 |
| `POST` | `/trips/{trip_id}/events/{event_id}/photos/uploads/{upload_id}/complete` | 업로드 완료 확인·서버 검증 접수 |
| `GET` | `/trips/{trip_id}/events/{event_id}/photos/{photo_id}` | 사진 상태·설명·순서와 권한 확인된 임시 열람 정보 조회 |
| `PATCH` | `/trips/{trip_id}/events/{event_id}/photos/{photo_id}` | 허용된 사진 설명·순서 수정 |
| `DELETE` | `/trips/{trip_id}/events/{event_id}/photos/{photo_id}` | 사진 접근 차단·파일 및 연결 삭제 접수 |

게임 결과·결정 카드는 해당 도메인의 실제 상태 전이로 생성한다. `POST /events`와 `PATCH /events/{event_id}`에서 시스템 결과·원본 시각을 조작할 수 없다. 사진 업로드 준비·전송·검증·공개 완료는 별도 상태로 유지하고, 완료 요청만으로 파일을 신뢰하지 않는다. 바이너리 전송 대상은 준비 응답이 정한 비공개 객체 저장소의 임시 주소를 사용하며 실제 제공자·파일 제한은 미정이다.

삭제 응답의 상태 코드는 삭제 접수와 실제 파일 정리 완료를 구분해 정한다. 삭제 중인 사진은 새 열람 요청에 제공하지 않으며, 사진 추가로 기록의 `occurred_at`을 바꾸지 않는다. [타임라인·사진 정책](../../product/timeline.md)

## WebSocket 알림

연결 경로는 `/api/v1/meetings/{meeting_id}/ws`를 제안한다. REST와 같은 참여자·모임 권한을 검사하고, 세션 만료·탈퇴 시 연결 권한도 갱신한다. 인증 정보의 전달 방식은 세션 설계와 함께 정하며 영구 토큰을 URL query에 넣는 방식으로 고정하지 않는다. FastAPI의 [WebSocket 안내](https://fastapi.tiangolo.com/advanced/websockets/)를 참고한다.

| 이벤트 예시 | 내용 |
| --- | --- |
| `meeting.updated` | 참여·목적·조건 상태 변경 |
| `game.updated` | 라운드 진행·제출 접수·결과 확정 |
| `decision.created` | 최종 결정 저장 |
| `agent.run.updated` | 실행 상태·공개 결과 준비 |
| `conversation.message.created` | 최종 저장된 대화 메시지 |
| `timeline.event.updated` | 여행 기록 생성·수정·삭제 |
| `photo.updated` | 업로드 검증·공개·삭제 상태 변경 |

이벤트 공통 envelope에는 `event_id`, `type`, `schema_version`, `meeting_id`, `resource_id`, `resource_version`, `occurred_at`을 제안한다. 저장이 완료된 상태를 알리며, 앱이 이벤트를 중복 수신해도 같은 변경을 두 번 적용하지 않게 한다. 스트리밍 임시 출력은 최종 저장 메시지와 구분하는 별도 계약이 필요하다.

게임 제출·대화 입력·기록 수정은 REST로 처리하고 WebSocket은 상태 변경을 알리는 용도로 시작한다. 이벤트의 지속 보관·누락 재생은 아직 보장하지 않는다. 재연결·누락·순서 역전이 의심되면 REST로 모임 상태·실행 상태·메시지 cursor·타임라인을 다시 조회한다. 여러 worker·서버로 확장할 때는 공통 이벤트 전달 수단을 먼저 마련한다.

## 도메인별 처리 책임

| API 범위 | 담당 도메인 |
| --- | --- |
| 본인 정보·인증 기반 | [users](../users/users.md) |
| 모임·참여·목적·GPS | [meetings](../meetings/meetings.md) |
| 여행 목록·보관 범위 | [trips](../trips/trips.md) |
| 게임·라운드·제출·결과 | [games](../games/games.md) |
| 최종 선택·변경 이력 | [decisions](../decisions/decisions.md) |
| 기록 생성·수정·삭제·시간순 조회 | [timeline](../timeline/timeline.md) |
| 사진 업로드·검증·열람·삭제 | [photos](../photos/photos.md) |
| 대화·추천 실행·취소·공개 응답 | [agents](../agents/agents.md), 저장·조회는 [histories](../histories/histories.md)와 협력 |

API 버전은 `api`에서 도메인 `routers.py`를 등록해 구성한다. 게임·결정의 원본을 해당 도메인이 확정한 뒤 타임라인에 연결하며, 범용 기록 쓰기 API로 시스템 원본을 수정하지 않는다.

## 후속 확정 사항

- 인증·게스트·여행 후 복구 수단, 초대 계약과 권한별 오류 노출 방식
- 목적·GPS 유효성·상태 버전·페이지 cursor·오류 코드의 실제 Pydantic 스키마
- 에이전트 실행 스케줄링·복구·취소·처리 한도와 제출 마감 정책
- 대화·모임 전체 기록 삭제 권한, 삭제 작업 조회·실패 복구 계약
- 여행 상세·이름·표시 시간대 수정·종료, 명시적 게임 불참·라운드 무효화, 결정 변경, 시스템 결과 카드의 작성자별 추가 메모 등 각 도메인 요구사항의 미나열 API 계약
- 각 도메인의 실제 Pydantic·ORM 모델과 마이그레이션, 공통 트랜잭션·도메인 사이 호출 인터페이스

모든 endpoint를 구현한 것으로 표시하지 않고, 실제 구현이 추가될 때 OpenAPI·테스트·이 문서의 상태를 함께 갱신한다.

목적·조건 PATCH는 생략한 필드를 유지하고 constraints/custom_purpose의 명시적 null은 값을 지운다. purpose=null은 거절하며 기존 값과 합친 최종 목적을 검증한다. expected_version만 보낸 빈 변경은 버전을 증가시키지 않는다. 직접 입력 목적에는 1~100자의 custom_purpose가 필요하다.
