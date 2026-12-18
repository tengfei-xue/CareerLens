"""Continuously publish durable research outbox events to Celery."""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
from uuid import UUID, uuid4

from cr_core.config import get_settings
from cr_core.database import create_db_engine
from cr_core.learning_refresh import SCAN_INTERVAL, refresh_due
from cr_core.research.tasks import (
    classify_abandoned_started_operations,
    close_abandoned_reconciling_tasks,
    close_orphaned_initial_outbox,
    dispatch_one,
    schedule_expired_research_deliveries,
)
from cr_core.sources.jobs.storage import dispatch_one_discovery
from cr_core.tenancy import WorkspaceContext
from sqlalchemy import text

from cr_worker.queues import JOB_DISCOVERY_QUEUE

logger = logging.getLogger("cr.worker.dispatcher")
POLL_INTERVAL_SECONDS = 0.5
ERROR_RETRY_SECONDS = 5
RECOVERY_SCAN_INTERVAL_SECONDS = 15
RECOVERY_SCAN_LIMIT = 20
RECOVERY_ENABLED_ENV = "CR_RESEARCH_DELIVERY_RECOVERY_ENABLED"
DYNAMIC_TARGETS_ENV = "CR_DISPATCHER_DYNAMIC_TARGETS"
TARGET_REFRESH_SECONDS = 1
TARGET_LIMIT = 200


def recovery_enabled() -> bool:
    value = os.getenv(RECOVERY_ENABLED_ENV, "false").strip().lower()
    if value not in {"true", "false"}:
        raise RuntimeError(f"{RECOVERY_ENABLED_ENV} must be true or false")
    return value == "true"


def dispatcher_identity() -> WorkspaceContext:
    try:
        return WorkspaceContext(
            UUID(os.environ["CR_DISPATCHER_WORKSPACE_ID"]),
            UUID(os.environ["CR_DISPATCHER_ACTOR_ID"]),
        )
    except (KeyError, ValueError):
        raise RuntimeError("Dispatcher workspace and actor configuration is required") from None


def dispatcher_identities() -> tuple[WorkspaceContext, ...]:
    """Parse the server-owned owner targets used for dispatch and recovery."""
    raw = os.getenv("CR_DISPATCHER_TARGETS", "").strip()
    if not raw:
        return (dispatcher_identity(),)
    targets = []
    try:
        for value in raw.split(","):
            workspace, actor = value.strip().split(":", 1)
            targets.append(WorkspaceContext(UUID(workspace), UUID(actor)))
    except (ValueError, TypeError):
        raise RuntimeError("CR_DISPATCHER_TARGETS must contain workspace:actor pairs") from None
    if not targets or len(set(targets)) != len(targets):
        raise RuntimeError("CR_DISPATCHER_TARGETS must contain unique targets")
    return tuple(targets)


def dynamic_targets_enabled() -> bool:
    value = os.getenv(DYNAMIC_TARGETS_ENV, "true").strip().lower()
    if value not in {"true", "false"}:
        raise RuntimeError(f"{DYNAMIC_TARGETS_ENV} must be true or false")
    return value == "true"


def discover_targets(engine, limit: int = TARGET_LIMIT) -> tuple[WorkspaceContext, ...]:
    """Read the security-definer listing of workspaces with pending work."""
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT workspace_id,actor_id FROM public.cr_dispatch_targets(:limit)"),
            {"limit": limit},
        ).all()
    return tuple(WorkspaceContext(workspace, actor) for workspace, actor in rows)


def run_dispatch_loop(
    engine,
    identities,
    owner,
    send,
    stop_event,
    *,
    send_discovery=None,
    send_learning=None,
    poll_interval=POLL_INTERVAL_SECONDS,
    enable_recovery=False,
    target_refresh_seconds=TARGET_REFRESH_SECONDS,
    refresh_targets=None,
):
    if isinstance(identities, WorkspaceContext):
        identities = (identities,)
    if not identities:
        raise RuntimeError("At least one dispatcher target is required")
    configured_identities = tuple(identities)
    next_recovery_scan = {identity: 0.0 for identity in identities}
    next_reconciling_scan = {identity: 0.0 for identity in identities}
    next_learning_scan = dict.fromkeys(identities, 0.0)
    next_target_scan = 0.0
    target_index = 0
    while not stop_event.is_set():
        dispatched = False
        failed = False
        now = time.monotonic()
        if refresh_targets is not None and now >= next_target_scan:
            next_target_scan = now + target_refresh_seconds
            try:
                discovered = refresh_targets()
            except Exception:
                logger.exception("dispatch_target_discovery_failed")
            else:
                # Discovered targets are the currently pending owners, not a
                # permanent history. Keeping every old account here made each
                # half-second poll grow with the whole user table.
                merged = tuple(dict.fromkeys((*configured_identities, *discovered)))
                if merged != identities:
                    identities = merged
                    if target_index >= len(identities):
                        target_index = 0
                    for item in identities:
                        next_recovery_scan.setdefault(item, 0.0)
                        next_reconciling_scan.setdefault(item, 0.0)
                        next_learning_scan.setdefault(item, 0.0)
        identity = identities[target_index]
        target_index = (target_index + 1) % len(identities)
        try:
            if enable_recovery and now >= next_recovery_scan[identity]:
                next_recovery_scan[identity] = now + RECOVERY_SCAN_INTERVAL_SECONDS
                schedule_expired_research_deliveries(engine, identity, limit=RECOVERY_SCAN_LIMIT)
            if now >= next_reconciling_scan[identity]:
                next_reconciling_scan[identity] = now + RECOVERY_SCAN_INTERVAL_SECONDS
                # Older builds could fail a task before its STARTED operation was
                # classified, leaving a hold no worker can settle. Converge those
                # rows to UNKNOWN with the same restricted writer.
                classify_abandoned_started_operations(engine, identity, limit=RECOVERY_SCAN_LIMIT)
                # A reconciling run whose model result is UNKNOWN and which has
                # no publication can never produce a report. Sweep it here so a
                # failed model call ends the task instead of blocking the task
                # list until someone opens the manual recovery page. This is a
                # bounded terminal transition, not delivery replay, so it must
                # not depend on the delivery-recovery switch.
                closed = close_abandoned_reconciling_tasks(
                    engine, identity, limit=RECOVERY_SCAN_LIMIT
                )
                if closed:
                    logger.info(
                        "reconciling_tasks_closed workspace=%s count=%s",
                        identity.workspace_id,
                        closed,
                    )
                retired = close_orphaned_initial_outbox(engine, identity, limit=RECOVERY_SCAN_LIMIT)
                if retired:
                    logger.info(
                        "orphaned_initial_outbox_retired workspace=%s count=%s",
                        identity.workspace_id,
                        retired,
                    )
            dispatched = dispatch_one(engine, identity, send, owner=owner)
            # Job searches are short and independent per user. Sweep every
            # pending owner each cycle instead of making later users wait a
            # full round-robin turn behind everyone else.
            for discovery_identity in identities:
                if dispatch_one_discovery(
                    engine,
                    discovery_identity,
                    send_discovery or send,
                    owner=owner,
                ):
                    dispatched = True
            if send_learning and now >= next_learning_scan[identity]:
                next_learning_scan[identity] = now + SCAN_INTERVAL.total_seconds()
                if refresh_due(engine, identity):
                    send_learning(
                        {
                            "workspace_id": str(identity.workspace_id),
                            "actor_id": str(identity.actor_id),
                        }
                    )
        except Exception:
            failed = True
            # Keep the loop alive, but record the failing statement: a bare
            # error type cannot distinguish a dead pool from a bad payload.
            logger.exception("outbox_dispatch_failed")
        if not dispatched or failed:
            stop_event.wait(ERROR_RETRY_SECONDS if failed else poll_interval)


def main() -> None:
    from cr_worker.app import app as celery_app

    settings = get_settings()
    identities = dispatcher_identities()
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

    def send_discovery(payload):
        celery_app.send_task(
            "cr.jobs.discover",
            args=[payload],
            queue=JOB_DISCOVERY_QUEUE,
            retry=False,
        )

    def send_learning(payload):
        celery_app.send_task(
            "cr.learning.refresh",
            args=[payload],
            queue="cr-infrastructure",
            retry=False,
            expires=int(SCAN_INTERVAL.total_seconds()),
        )

    owner = f"{socket.gethostname()}:{uuid4()}"
    refresh_targets = (lambda: discover_targets(engine)) if dynamic_targets_enabled() else None
    try:
        run_dispatch_loop(
            engine,
            identities,
            owner,
            send,
            stop_event,
            poll_interval=POLL_INTERVAL_SECONDS,
            send_discovery=send_discovery,
            send_learning=send_learning,
            enable_recovery=recovery_enabled(),
            refresh_targets=refresh_targets,
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
