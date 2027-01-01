from celery import Celery
from cr_core.config import get_settings

from cr_worker.presence import TaskWorkerPresence
from cr_worker.queues import TASK_ROUTES
from cr_worker.results import RESULT_BACKEND

settings = get_settings()
app = Celery(
    "cr",
    broker=settings.redis_url.get_secret_value(),
    backend=RESULT_BACKEND,
    include=["cr_worker.tasks"],
)
app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_default_queue="cr-infrastructure",
    task_routes=TASK_ROUTES,
    worker_prefetch_multiplier=1,
    # The consumer publishes its own expiring heartbeat. Redis channel access
    # is unnecessary and a rejected pidbox subscription terminates the worker.
    worker_enable_remote_control=False,
    broker_connection_retry_on_startup=True,
    broker_connection_timeout=3,
    # A research task can hold the consumer for minutes while a model request
    # runs. A 5s socket read timeout made the broker connection expire mid-task
    # and Celery cancelled the in-flight run; keep the timeout above the longest
    # task budget instead of treating a long task as a dead socket.
    broker_transport_options={"socket_connect_timeout": 3, "socket_timeout": 30},
    redis_socket_connect_timeout=3,
    redis_socket_timeout=30,
    worker_cancel_long_running_tasks_on_connection_loss=False,
    result_expires=3600,
    task_time_limit=1200,
    task_soft_time_limit=1170,
    worker_hijack_root_logger=False,
)
app.steps["consumer"].add(TaskWorkerPresence)
