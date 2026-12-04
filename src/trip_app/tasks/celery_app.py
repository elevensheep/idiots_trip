"""API 발행자와 워커에 공통인 Celery 설정."""

from ssl import CERT_REQUIRED

from celery import Celery

from trip_app.core.config import GatewaySettings


def create_celery(settings: GatewaySettings) -> Celery:
    broker = settings.celery_broker_url.get_secret_value()
    backend = settings.celery_result_backend.get_secret_value()
    app = Celery("trip_app", broker=broker, backend=backend, set_as_current=False)
    app.conf.update(
        task_default_queue="trip_app.api",
        accept_content=["json"],
        task_serializer="json",
        result_serializer="json",
        result_expires=60,
        task_publish_retry=False,
        worker_prefetch_multiplier=1,
        broker_transport_options={"socket_connect_timeout": 2, "socket_timeout": 2},
        redis_socket_connect_timeout=2,
        redis_socket_timeout=2,
        result_backend_transport_options={"retry_policy": {"max_retries": 0}},
    )
    if broker.startswith("rediss://"):
        app.conf.broker_use_ssl = {"ssl_cert_reqs": CERT_REQUIRED, "ssl_check_hostname": True}
    if backend.startswith("rediss://"):
        app.conf.redis_backend_use_ssl = {
            "ssl_cert_reqs": CERT_REQUIRED,
            "ssl_check_hostname": True,
        }
    return app
