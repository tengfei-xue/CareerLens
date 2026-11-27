from celery import Celery
from cr_core.config import get_settings

from cr_worker.presence import TaskWorkerPresence
from cr_worker.queues import TASK_ROUTES

settings = get_settings()
app = Celery(
    "cr",
    broker=settings.redis_url.get_secret_value(),
    backend=settings.redis_url.get_secret_value(),
    include=["cr_worker.tasks"],
)
app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_default_queue="cr-infrastructure",
    task_routes=TASK_ROUTES,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_connection_timeout=3,
    broker_transport_options={"socket_connect_timeout": 3, "socket_timeout": 5},
    redis_socket_connect_timeout=3,
    redis_socket_timeout=5,
    result_expires=3600,
    task_time_limit=1200,
    task_soft_time_limit=1170,
    worker_hijack_root_logger=False,
)
app.steps["consumer"].add(TaskWorkerPresence)
