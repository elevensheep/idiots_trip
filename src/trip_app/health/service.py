from dataclasses import dataclass

from trip_app.core.client import LLMClientPool
from trip_app.core.database import Database
from trip_app.core.exceptions import PoolClosedError, PoolUnavailableError
from trip_app.health.schemas import Liveness, Readiness


@dataclass(frozen=True, slots=True)
class HealthService:
    llm_pool: LLMClientPool
    llm_configured: bool
    database: Database | None = None

    def liveness(self) -> Liveness:
        return Liveness()

    async def readiness(self) -> Readiness:
        """LLM 자원 상태와, 활성화한 DB의 실제 SELECT 연결을 확인한다."""
        if self.llm_pool.closed:
            raise PoolClosedError
        if self.llm_pool.usable == 0:
            raise PoolUnavailableError
        if self.database is not None:
            await self.database.check_connection()
        return Readiness(
            llm="configured" if self.llm_configured else "unconfigured",
            database="connected" if self.database is not None else "unconfigured",
        )
