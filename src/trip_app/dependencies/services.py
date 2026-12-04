from typing import Annotated

from fastapi import Depends

from trip_app.core.client import LLMClientPool
from trip_app.core.resources import AppResources
from trip_app.dependencies.clients import get_llm_pool
from trip_app.dependencies.resources import get_resources
from trip_app.health.service import HealthService


def get_health_service(
    resources: Annotated[AppResources, Depends(get_resources)],
    llm_pool: Annotated[LLMClientPool, Depends(get_llm_pool)],
) -> HealthService:
    return HealthService(
        llm_pool=llm_pool,
        llm_configured=resources.llm_configured,
        database=resources.database,
    )
