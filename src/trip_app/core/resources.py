"""앱 수명 동안 소유하는 자원. 요청별 대화 상태는 보관하지 않는다."""

from dataclasses import dataclass

from trip_app.agents.graph import RecommendationGraph
from trip_app.core.client import LLMClientPool
from trip_app.core.config import Settings
from trip_app.core.database import Database


class AppNotReadyError(RuntimeError):
    """lifespan 밖이거나 아직 앱 자원이 준비되지 않음."""


@dataclass(frozen=True, slots=True)
class AppResources:
    settings: Settings
    llm_pool: LLMClientPool
    llm_configured: bool
    database: Database | None = None
    recommendation_graph: RecommendationGraph | None = None
