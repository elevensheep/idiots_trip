from starlette.requests import HTTPConnection

from trip_app.core.exceptions import AppNotReadyError
from trip_app.core.resources import AppResources


def get_resources(connection: HTTPConnection) -> AppResources:
    resources = getattr(connection.app.state, "resources", None)
    if resources is None:
        raise AppNotReadyError
    return resources
