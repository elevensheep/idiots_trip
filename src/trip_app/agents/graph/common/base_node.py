"""그래프 노드의 비동기 실행 및 로그 계약."""

import asyncio
from abc import ABC, abstractmethod
from time import perf_counter

from trip_app.agents.graph.common.status import GraphStatus
from trip_app.core.logger import get_logger

logger = get_logger("trip_app.agents.graph")


class BaseNode[StateT](ABC):
    def __init__(self, *, graph_name: str, name: str):
        self.graph_name = graph_name
        self.name = name

    async def __call__(self, state: StateT) -> dict:
        started_at = perf_counter()
        log = logger.bind(graph=self.graph_name, node=self.name)
        log.debug("graph.node.started", status=GraphStatus.RUNNING.value)
        try:
            update = await self.run(state)
        except asyncio.CancelledError:
            log.info(
                "graph.node.cancelled",
                status=GraphStatus.CANCELLED.value,
                duration_ms=round((perf_counter() - started_at) * 1000, 3),
            )
            raise
        except Exception:
            log.error(
                "graph.node.failed",
                status=GraphStatus.FAILED.value,
                duration_ms=round((perf_counter() - started_at) * 1000, 3),
                exc_info=True,
            )
            raise
        log.info(
            "graph.node.completed",
            status=update.get("status", GraphStatus.SUCCEEDED).value,
            duration_ms=round((perf_counter() - started_at) * 1000, 3),
        )
        return update

    @abstractmethod
    async def run(self, state: StateT) -> dict:
        """현재 상태에서 계산한 변경만 반환한다."""
