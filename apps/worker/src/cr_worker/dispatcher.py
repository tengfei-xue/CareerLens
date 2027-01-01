"""Continuously publish durable research outbox events to Celery."""

from __future__ import annotations

import logging
import signal
import socket
import threading
import time
from collections import OrderedDict
from itertools import islice
from uuid import uuid4

from cr_core.config import get_settings
from cr_core.database import create_db_engine
from cr_core.learning_refresh import SCAN_INTERVAL, refresh_due
from cr_core.research.tasks import (
    classify_abandoned_started_operations,
    close_abandoned_reconciling_tasks,
    close_orphaned_initial_outbox,
    converge_expired_controlled_runs,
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
DISCOVERY_SCAN_INTERVAL_SECONDS = 10
TARGET_LIMIT = 200
TARGET_CACHE_PRUNE_INTERVAL_SECONDS = 300
TARGET_CACHE_TTL_SECONDS = 3600


def discover_targets(engine, limit: int = TARGET_LIMIT) -> tuple[WorkspaceContext, ...]:
    """Read the security-definer listing of workspaces with pending work."""
    # The database function advances a durable cursor. A plain connect() would
    # roll that update back when SQLAlchemy closes its implicit transaction.
    with engine.begin() as connection:
        rows = connection.execute(
            text("SELECT workspace_id,actor_id FROM public.cr_dispatch_targets(:limit)"),
            {"limit": limit},
        ).all()
    return tuple(WorkspaceContext(workspace, actor) for workspace, actor in rows)


def _prune_target_caches(
    last_seen, current_page, protected, caches, *, now: float, ttl: float
) -> int:
    # Entries are ordered by their last visit. Bound both inspection and removal.
    removed = 0
    for item in tuple(islice(last_seen, TARGET_LIMIT)):
        if now - last_seen[item] < ttl:
            break
        del last_seen[item]
        if item in current_page or item in protected:
            last_seen[item] = now
            continue
        for cache in caches:
            cache.pop(item, None)
        removed += 1
    return removed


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
    refresh_targets=None,
):
    if isinstance(identities, WorkspaceContext):
        identities = (identities,)
    configured_identities = tuple(identities)
    next_recovery_scan = {identity: 0.0 for identity in identities}
    next_reconciling_scan = {identity: 0.0 for identity in identities}
    next_learning_scan = dict.fromkeys(identities, 0.0)
    next_discovery_scan = dict.fromkeys(identities, 0.0)
    target_last_seen: OrderedDict[WorkspaceContext, float] = OrderedDict()
    next_prune_at = TARGET_CACHE_PRUNE_INTERVAL_SECONDS
    protected = set(configured_identities)
    target_index = 0
    page_dispatched = False
    page_failed = False

    def wait(timeout):
        stop_event.wait(timeout)
        return stop_event.is_set()

    while not stop_event.is_set():
        if refresh_targets is not None and (not identities or target_index >= len(identities)):
            if identities and (not page_dispatched or page_failed):
                if wait(ERROR_RETRY_SECONDS if page_failed else poll_interval):
                    break
            page_dispatched = False
            page_failed = False
            try:
                discovered = refresh_targets()
            except Exception:
                logger.exception("dispatch_target_discovery_failed")
                identities = ()
                target_index = 0
                if wait(ERROR_RETRY_SECONDS):
                    break
                continue
            else:
                # A page is processed to completion before the persistent
                # database cursor advances again. Refreshing every tick used to
                # discard most of each page and starve its later identities.
                identities = tuple(dict.fromkeys(discovered)) or configured_identities
                target_index = 0
                for item in identities:
                    next_recovery_scan.setdefault(item, 0.0)
                    next_reconciling_scan.setdefault(item, 0.0)
                    next_learning_scan.setdefault(item, 0.0)
                    next_discovery_scan.setdefault(item, 0.0)
        elif refresh_targets is None and target_index >= len(identities):
            if identities and (not page_dispatched or page_failed):
                if wait(ERROR_RETRY_SECONDS if page_failed else poll_interval):
                    break
            target_index = 0
            page_dispatched = False
            page_failed = False
        now = time.monotonic()
        if refresh_targets is not None and target_index == 0 and now >= next_prune_at:
            removed = _prune_target_caches(
                target_last_seen,
                set(identities),
                protected,
                (
                    next_recovery_scan,
                    next_reconciling_scan,
                    next_learning_scan,
                    next_discovery_scan,
                ),
                now=now,
                ttl=TARGET_CACHE_TTL_SECONDS,
            )
            next_prune_at = now + (
                poll_interval if removed == TARGET_LIMIT else TARGET_CACHE_PRUNE_INTERVAL_SECONDS
            )
        if not identities:
            if wait(poll_interval):
                break
            continue
        identity = identities[target_index]
        target_index += 1
        target_last_seen[identity] = now
        target_last_seen.move_to_end(identity)

        def attempt(name, operation, *, default=False):
            nonlocal page_failed
            try:
                return operation()
            except Exception:
                page_failed = True
                logger.exception("outbox_dispatch_failed operation=%s", name)
                return default

        if enable_recovery and now >= next_recovery_scan[identity]:
            next_recovery_scan[identity] = now + RECOVERY_SCAN_INTERVAL_SECONDS
            scheduled = attempt(
                "expired_delivery",
                lambda: schedule_expired_research_deliveries(
                    engine, identity, limit=RECOVERY_SCAN_LIMIT
                ),
                default=0,
            )
            if scheduled:
                page_dispatched = True
        if now >= next_reconciling_scan[identity]:
            next_reconciling_scan[identity] = now + RECOVERY_SCAN_INTERVAL_SECONDS
            settled_controls = attempt(
                "control_convergence",
                lambda: converge_expired_controlled_runs(
                    engine, identity, limit=RECOVERY_SCAN_LIMIT
                ),
                default=0,
            )
            if settled_controls:
                page_dispatched = True
                logger.info(
                    "research_controls_converged workspace=%s count=%s",
                    identity.workspace_id,
                    settled_controls,
                )
            # Older builds could fail a task before its STARTED operation was
            # classified, leaving a hold no worker can settle. Converge those
            # rows to UNKNOWN with the same restricted writer.
            classified = attempt(
                "started_operation_classification",
                lambda: classify_abandoned_started_operations(
                    engine, identity, limit=RECOVERY_SCAN_LIMIT
                ),
                default=0,
            )
            if classified:
                page_dispatched = True
            # A reconciling run whose model result is UNKNOWN and which has
            # no publication can never produce a report. This bounded terminal
            # transition does not depend on delivery replay.
            closed = attempt(
                "reconciling_cleanup",
                lambda: close_abandoned_reconciling_tasks(
                    engine, identity, limit=RECOVERY_SCAN_LIMIT
                ),
                default=0,
            )
            if closed:
                page_dispatched = True
                logger.info(
                    "reconciling_tasks_closed workspace=%s count=%s",
                    identity.workspace_id,
                    closed,
                )
            retired = attempt(
                "orphaned_outbox_cleanup",
                lambda: close_orphaned_initial_outbox(engine, identity, limit=RECOVERY_SCAN_LIMIT),
                default=0,
            )
            if retired:
                page_dispatched = True
                logger.info(
                    "orphaned_initial_outbox_retired workspace=%s count=%s",
                    identity.workspace_id,
                    retired,
                )
        dispatched = attempt(
            "research_outbox",
            lambda: dispatch_one(engine, identity, send, owner=owner),
            default=False,
        )
        if dispatched:
            page_dispatched = True
        if now >= next_discovery_scan[identity]:
            next_discovery_scan[identity] = now + DISCOVERY_SCAN_INTERVAL_SECONDS
            if attempt(
                "job_discovery",
                lambda: dispatch_one_discovery(
                    engine,
                    identity,
                    send_discovery or send,
                    owner=owner,
                ),
                default=False,
            ):
                page_dispatched = True
        if send_learning and now >= next_learning_scan[identity]:
            next_learning_scan[identity] = now + SCAN_INTERVAL.total_seconds()
            refreshed = attempt(
                "learning_refresh",
                lambda: refresh_due(engine, identity),
                default=False,
            )
            if refreshed:
                delivered = attempt(
                    "learning_delivery",
                    lambda: (
                        send_learning(
                            {
                                "workspace_id": str(identity.workspace_id),
                                "actor_id": str(identity.actor_id),
                            }
                        )
                        or True
                    ),
                )
                if delivered:
                    page_dispatched = True


def main() -> None:
    from cr_worker.app import app as celery_app

    settings = get_settings()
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

    def refresh_targets():
        return discover_targets(engine)

    try:
        run_dispatch_loop(
            engine,
            (),
            owner,
            send,
            stop_event,
            poll_interval=POLL_INTERVAL_SECONDS,
            send_discovery=send_discovery,
            send_learning=send_learning,
            enable_recovery=True,
            refresh_targets=refresh_targets,
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
