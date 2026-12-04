"""Celery CLI의 워커 진입점."""

from trip_app.core.config import GatewaySettings
from trip_app.tasks.celery_app import create_celery
from trip_app.tasks.http import register_http_tasks

settings = GatewaySettings()
app = create_celery(settings)
register_http_tasks(app, settings)
