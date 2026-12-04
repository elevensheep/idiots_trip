from typing import Annotated

from fastapi import Depends

from trip_app.core.client import LLMClientPool
from trip_app.core.resources import AppResources
from trip_app.dependencies.resources import get_resources


def get_llm_pool(resources: Annotated[AppResources, Depends(get_resources)]) -> LLMClientPool:
    """풀의 참조만 주입한다. 호출 슬롯은 호출 직전에 대여한다."""
    return resources.llm_pool
