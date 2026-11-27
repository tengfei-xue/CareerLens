"""Celery queues used to keep slow external discovery away from agent runs."""

JOB_DISCOVERY_QUEUE = "cr-job-discovery"

TASK_ROUTES = {"cr.jobs.discover": {"queue": JOB_DISCOVERY_QUEUE}}
