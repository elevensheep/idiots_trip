"""그래프 실행과 노드 로그가 공유하는 상태 값."""

from enum import StrEnum


class GraphStatus(StrEnum):
    RUNNING = "running"
    WAITING_FOR_GAME = "waiting_for_game"
    TIED = "tied"
    SUCCEEDED = "succeeded"
    INSUFFICIENT_CANDIDATES = "insufficient_candidates"
    TOOL_FAILED = "tool_failed"
    STALE = "stale"
    FAILED = "failed"
    CANCELLED = "cancelled"
