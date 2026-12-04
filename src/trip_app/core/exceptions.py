"""애플리케이션이 정의하고 처리하는 예외."""


class DomainError(Exception):
    """API 응답에 허용하는 업무 오류."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message


class AppNotReadyError(RuntimeError):
    """lifespan 밖이거나 아직 앱 자원이 준비되지 않음."""


class DatabaseError(RuntimeError):
    """외부 예외·접속 정보를 포함하지 않는 DB 오류."""

    def __init__(self, *args: object) -> None:
        super().__init__("Database operation failed.")


class DatabaseNotConfiguredError(DatabaseError):
    """업무 DB 미설정."""


class DatabaseClosedError(DatabaseError):
    """DB 자원이 닫혔거나 종료 중임."""


class DatabaseAcquireTimeoutError(DatabaseError):
    """연결 사용권 획득 시간 초과."""


class DatabaseCommandTimeoutError(DatabaseError):
    """DB 명령 실행 시간 초과."""


class DatabaseUnavailableError(DatabaseError):
    """DB를 사용할 수 없음."""


class DatabaseSessionOwnershipError(DatabaseError):
    """DB 세션을 소유하지 않는 task가 세션에 접근함."""


class LLMPoolError(Exception):
    """앱 계층 LLM 자원 오류."""


class PoolBusyError(LLMPoolError):
    """동시 사용 슬롯과 대기열 포화."""


class PoolClosedError(LLMPoolError):
    """풀 종료 또는 사용권 회수."""


class PoolUnavailableError(LLMPoolError):
    """정상 클라이언트 슬롯이 남아 있지 않음."""


class AcquireTimeoutError(LLMPoolError):
    """슬롯 획득 시간 초과."""


class CallTimeoutError(LLMPoolError):
    """호출·스트림·스트림 정리 시간 초과."""


class LLMNotConfiguredError(LLMPoolError):
    """외부 제공자 미연결."""


class LLMClientFatalError(LLMPoolError):
    """어댑터가 재사용 불가능하다고 분류한 오류."""


class DeadlineExpired(Exception):
    """LLM 풀의 제한 시간 만료. 제공자의 TimeoutError와 구분한다."""


class ProviderUnavailable(Exception):
    """외부 도구의 오류 세부 정보는 응답이나 추천 이력에 저장하지 않는다."""


class InvalidGraphInputError(ValueError):
    """호출하려는 그래프의 입력이 유효하지 않음."""


class PromptConfigurationError(RuntimeError):
    """프롬프트 리소스를 읽을 수 없거나 정의가 유효하지 않음."""


class GameRoundNotFoundError(LookupError):
    """게임 서비스에 해당 라운드가 없음."""


class GameRoundMismatchError(RuntimeError):
    """게임 서비스가 요청과 일치하지 않는 라운드를 반환함."""
