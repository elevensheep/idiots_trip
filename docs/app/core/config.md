# config: 환경 설정

`src/trip_app/core/config.py`는 환경별 설정을 읽고 검증해 불변에 가까운 설정 객체를 제공한다. Pydantic Settings 도입을 권장하며 의존성·버전·실행 환경은 구현 시 확정한다. 이 문서의 변수명은 초안이며 현재 적용된 환경 변수가 아니다.

## 설정 항목

| 구분 | 변수명 제안 | 검증·운영 기준 |
| --- | --- | --- |
| 앱 | `APP_ENV`, `LOG_LEVEL` | 환경·로그 수준 허용값 확인 |
| 업무 DB | `DATABASE_URL`, `DB_POOL_SIZE`, `DB_POOL_TIMEOUT_SECONDS` | 비동기 드라이버, 양수 한도, 환경별 비밀 주입 |
| LLM 연결 | `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY` | 제공자·모델은 아직 미정, 비밀 키 필수 여부는 제공자별 검증 |
| LLM 풀 | `LLM_POOL_SIZE`, `LLM_MAX_WAITERS`, `LLM_ACQUIRE_TIMEOUT_SECONDS` | 동시 사용·대기열·대기 시간에 유한한 상한 적용 |
| LLM 호출 | `LLM_CALL_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES` | 실행 전체 제한 시간 안에서 재시도, 재시도 횟수는 0 이상 |
| LLM 전송 | `LLM_HTTP_MAX_CONNECTIONS`, `LLM_HTTP_MAX_KEEPALIVE_CONNECTIONS` | SDK가 지원하는 경우만 매핑, 클라이언트 수에 따른 전체 연결 수 계산 |
| 그래프 | `AGENT_RUN_TIMEOUT_SECONDS`, `AGENT_MAX_STEPS` | 무한 반복·장기 점유 방지 |
| 종료 | `SHUTDOWN_GRACE_SECONDS` | 진행 작업 정리 후 자원 해제까지의 유한한 대기 |
| 지도·검색·사진 | 제공자별 URL·자격 증명·업로드 한도 | 실제 제공자 결정 후 구체화 |

풀 크기·시간·재시도 기본값은 부하·비용·응답 시간 검증 후 정한다. Codex의 개발용 모델 설정을 앱의 `LLM_MODEL`로 자동 사용하지 않는다.

## 로딩과 사용

앱 시작 시 환경 변수와 검증한 배포 비밀을 읽고 설정 오류는 요청 수락 전에 드러내도록 한다. 개발용 `.env`를 지원한다면 실제 비밀 파일은 Git에서 제외하고 비밀값 없는 예시만 문서화한다. 설정 객체는 `main.py`가 [클라이언트 풀](./client.md)과 DB 자원을 생성할 때 전달한다. 서비스가 호출마다 환경 변수를 읽거나 설정을 수정하지 않는다.

필수 자원의 준비 실패는 시작 실패로 처리하고, 선택 자원의 부분 운영은 명시적인 정책이 있을 때만 허용한다. 키·URL에 포함된 자격 증명·전체 설정 덤프를 로그나 오류 응답에 노출하지 않는다. 키 교체와 모델 변경은 풀 재생성 또는 재시작 정책으로 처리한다.

## 검증 기준

필수값 누락, 잘못된 형식, 음수·0 한도, 지원하지 않는 제공자 조합, 잘못된 연결 한도, 테스트별 설정 격리와 비밀값 마스킹을 확인한다. 실제 도입 시 [FastAPI 설정 안내](https://fastapi.tiangolo.com/advanced/settings/)와 제공자 SDK의 지원 옵션을 확인한다.
