"""Continuously publish durable research outbox events to Celery."""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
from uuid import UUID, uuid4

from cr_core.config import get_settings
from cr_core.database import create_db_engine
from cr_core.research.tasks import dispatch_one, schedule_expired_research_deliveries
from cr_core.tenancy import WorkspaceContext

logger = logging.getLogger("cr.worker.dispatcher")
POLL_INTERVAL_SECONDS = 1
ERROR_RETRY_SECONDS = 5


def dispatcher_identity() -> WorkspaceContext:
    try:
        return WorkspaceContext(
            UUID(os.environ["CR_DISPATCHER_WORKSPACE_ID"]),
            UUID(os.environ["CR_DISPATCHER_ACTOR_ID"]),
        )
    except (KeyError, ValueError):
        raise RuntimeError("Dispatcher workspace and actor configuration is required") from None


def run_dispatch_loop(engine, identity, owner, send, stop_event, *, poll_interval=1):
    while not stop_event.is_set():
        try:
            schedule_expired_research_deliveries(engine, identity)
            dispatched = dispatch_one(engine, identity, send, owner=owner)
        except Exception as exc:
            logger.warning("outbox_dispatch_failed error_type=%s", type(exc).__name__)
            stop_event.wait(ERROR_RETRY_SECONDS)
            continue
        if not dispatched:
            stop_event.wait(poll_interval)


def main() -> None:
    from cr_worker.app import app as celery_app

    settings = get_settings()
    identity = dispatcher_identity()
    engine = create_db_engine(settings)
    stop_event = threading.Event()

    def stop(signum, frame):
        stop_event.set()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    def send(payload):
        celery_app.send_task(
            "cr.research.run",
            args=[payload],
            queue="cr-infrastructure",
            retry=False,
        )

    owner = f"{socket.gethostname()}:{uuid4()}"
    try:
        run_dispatch_loop(
            engine,
            identity,
            owner,
            send,
            stop_event,
            poll_interval=POLL_INTERVAL_SECONDS,
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
