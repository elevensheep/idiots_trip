from typing import Annotated

from fastapi import APIRouter, Depends

from trip_app.api.errors import error_responses
from trip_app.dependencies.services import get_health_service
from trip_app.health.schemas import Liveness, Readiness
from trip_app.health.service import HealthService

router = APIRouter(prefix="/health", tags=["health"], responses=error_responses(500, 503))
HealthDependency = Annotated[HealthService, Depends(get_health_service)]


@router.get("/live", response_model=Liveness)
async def liveness(service: HealthDependency) -> Liveness:
    return service.liveness()


@router.get("/ready", response_model=Readiness, responses=error_responses(504))
async def readiness(service: HealthDependency) -> Readiness:
    return await service.readiness()
