from typing import Annotated

from fastapi import Depends

from trip_app.core.config import Settings
from trip_app.core.resources import AppResources
from trip_app.dependencies.resources import get_resources


def get_settings(resources: Annotated[AppResources, Depends(get_resources)]) -> Settings:
    return resources.settings
