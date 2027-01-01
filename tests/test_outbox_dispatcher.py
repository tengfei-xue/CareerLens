from uuid import uuid4

import pytest
from cr_core.research.tasks import OutboxClaim
from cr_core.tenancy import WorkspaceContext
from cr_worker import dispatcher


@pytest.fixture(autouse=True)
def isolate_control_convergence(monkeypatch):
    monkeypatch.setattr(dispatcher, "converge_expired_controlled_runs", lambda *a, **k: 0)


def test_dispatch_one_submits_claim_after_success(monkeypatch):
    claim = OutboxClaim(uuid4(), uuid4(), uuid4(), {"task_id": "synthetic"})
    submitted = []
    released = []
    sent = []
    monkeypatch.setattr("cr_core.research.tasks.claim_outbox", lambda *args: claim)
    monkeypatch.setattr(
        "cr_core.research.tasks.submit_outbox", lambda *args: submitted.append(args)
    )
    monkeypatch.setattr(
        "cr_core.research.tasks.release_outbox", lambda *args: released.append(args)
    )

    assert dispatcher.dispatch_one(
        None, WorkspaceContext(uuid4(), uuid4()), sent.append, owner="d1"
    )
    assert sent == [claim.payload]
    assert len(submitted) == 1 and submitted[0][2:] == (claim.event_id, "d1")
    assert released == []


def test_dispatch_one_releases_claim_when_send_fails(monkeypatch):
    claim = OutboxClaim(uuid4(), uuid4(), uuid4(), {"task_id": "synthetic"})
    released = []
    monkeypatch.setattr("cr_core.research.tasks.claim_outbox", lambda *args: claim)
    monkeypatch.setattr(
        "cr_core.research.tasks.release_outbox", lambda *args: released.append(args)
    )

    def fail_send(_):
        raise ConnectionError("synthetic broker failure")

    with pytest.raises(ConnectionError, match="synthetic broker failure"):
        dispatcher.dispatch_one(None, WorkspaceContext(uuid4(), uuid4()), fail_send, owner="d1")
    assert len(released) == 1 and released[0][2:] == (claim.event_id, "d1")


def test_dispatch_loop_retries_after_failure_and_waits_when_idle(monkeypatch):
    outcomes = iter([RuntimeError("synthetic failure"), False])
    calls = []
    scans = []

    def dispatch(*args, **kwargs):
        calls.append((args, kwargs))
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    class StopAfterWaits:
        def __init__(self):
            self.waits = []
            self.stopped = False

        def is_set(self):
            return self.stopped

        def wait(self, timeout):
            self.waits.append(timeout)
            if len(self.waits) == 2:
                self.stopped = True

    stop = StopAfterWaits()
    monkeypatch.setattr(dispatcher, "dispatch_one", dispatch)
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", lambda *a, **k: False)
    monkeypatch.setattr(
        dispatcher, "schedule_expired_research_deliveries", lambda *a, **k: scans.append((a, k))
    )
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_orphaned_initial_outbox", lambda *a, **k: 0)
    dispatcher.run_dispatch_loop(
        object(),
        WorkspaceContext(uuid4(), uuid4()),
        "dispatcher",
        lambda _: None,
        stop,
        enable_recovery=True,
    )
    assert len(calls) == 2
    assert len(scans) == 1
    assert scans[0][1] == {"limit": 20}
    assert stop.waits == [dispatcher.ERROR_RETRY_SECONDS, dispatcher.POLL_INTERVAL_SECONDS]


def test_dispatch_loop_sweeps_job_discovery_for_every_pending_target(monkeypatch):
    first = WorkspaceContext(uuid4(), uuid4())
    second = WorkspaceContext(uuid4(), uuid4())
    visited = []

    class StopAfterTwoIdleWaits:
        def __init__(self):
            self.waits = 0

        def is_set(self):
            return self.waits >= 2

        def wait(self, _timeout):
            self.waits += 1

    monkeypatch.setattr(dispatcher, "dispatch_one", lambda *a, **k: False)
    monkeypatch.setattr(
        dispatcher,
        "dispatch_one_discovery",
        lambda _engine, identity, _send, *, owner: visited.append(identity) or False,
    )
    monkeypatch.setattr(dispatcher, "schedule_expired_research_deliveries", lambda *a, **k: None)
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_orphaned_initial_outbox", lambda *a, **k: 0)

    dispatcher.run_dispatch_loop(
        object(),
        (first, second),
        "dispatcher",
        lambda _: None,
        StopAfterTwoIdleWaits(),
        send_discovery=lambda _: None,
    )

    assert visited == [first, second]


def test_dispatch_loop_starts_without_targets_and_uses_discovered_work(monkeypatch):
    target = WorkspaceContext(uuid4(), uuid4())
    seen = []

    class StopAfterOneIdleWait:
        def __init__(self):
            self.stopped = False

        def is_set(self):
            return self.stopped

        def wait(self, _timeout):
            self.stopped = True

    monkeypatch.setattr(
        dispatcher,
        "dispatch_one",
        lambda _engine, identity, _send, **_kwargs: seen.append(identity) or False,
    )
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", lambda *a, **k: False)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_orphaned_initial_outbox", lambda *a, **k: 0)

    dispatcher.run_dispatch_loop(
        object(),
        (),
        "d",
        lambda _: None,
        StopAfterOneIdleWait(),
        refresh_targets=lambda: (target,),
    )

    assert seen == [target]


def test_dispatch_loop_adds_newly_discovered_targets(monkeypatch):
    first = WorkspaceContext(uuid4(), uuid4())
    second = WorkspaceContext(uuid4(), uuid4())
    seen = []

    def dispatch(_engine, identity, _send, **_kwargs):
        seen.append(identity)
        return False

    class StopAfterTwo:
        def __init__(self):
            self.waits = 0

        def is_set(self):
            return self.waits >= 2

        def wait(self, _timeout):
            self.waits += 1

    stop = StopAfterTwo()
    monkeypatch.setattr(dispatcher, "dispatch_one", dispatch)
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", lambda *a, **k: False)
    monkeypatch.setattr(dispatcher, "schedule_expired_research_deliveries", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_orphaned_initial_outbox", lambda *a, **k: 0)
    dispatcher.run_dispatch_loop(
        object(),
        first,
        "d",
        lambda _: None,
        stop,
        refresh_targets=lambda: (second,),
    )
    assert seen == [first, second]


def test_dispatch_loop_drops_discovered_targets_that_no_longer_have_work(monkeypatch):
    configured = WorkspaceContext(uuid4(), uuid4())
    active = WorkspaceContext(uuid4(), uuid4())
    completed = WorkspaceContext(uuid4(), uuid4())
    seen = []
    processed = []
    refreshes = 0

    def refresh():
        nonlocal refreshes
        refreshes += 1
        return (active, completed) if refreshes == 1 else (active,)

    class StopAfterEachPage:
        def __init__(self):
            self.stopped = False

        def is_set(self):
            return len(seen) >= 5

        def wait(self, _timeout):
            pass

    def discovery(_engine, identity, _send, **_kwargs):
        seen.append((refreshes, identity))
        return False

    clock = [100.0]

    def tick():
        clock[0] += 6.0
        return clock[0]

    monkeypatch.setattr(dispatcher.time, "monotonic", tick)
    monkeypatch.setattr(dispatcher, "dispatch_one", lambda *a, **k: False)
    monkeypatch.setattr(
        dispatcher,
        "dispatch_one",
        lambda _engine, identity, _send, **_kwargs: (
            processed.append((refreshes, identity)) or False
        ),
    )
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", discovery)
    monkeypatch.setattr(dispatcher, "schedule_expired_research_deliveries", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_orphaned_initial_outbox", lambda *a, **k: 0)

    dispatcher.run_dispatch_loop(
        object(),
        configured,
        "d",
        lambda _: None,
        StopAfterEachPage(),
        send_discovery=lambda _: None,
        refresh_targets=refresh,
    )

    assert [(number, identity) for number, identity in seen if number == 0] == [(0, configured)]
    assert {identity for round_number, identity in seen if round_number == 1} == {
        active,
        completed,
    }
    assert {identity for round_number, identity in processed if round_number == 2} == {
        active,
    }


def test_dispatch_loop_recovers_after_discovery_page_failure(monkeypatch):
    first = WorkspaceContext(uuid4(), uuid4())
    second = WorkspaceContext(uuid4(), uuid4())
    seen = []
    waits = []
    refreshes = 0

    def refresh():
        nonlocal refreshes
        refreshes += 1
        if refreshes == 2:
            raise TimeoutError("synthetic next page timeout")
        return (first,) if refreshes == 1 else (second,)

    def dispatch(_engine, identity, _send, **_kwargs):
        seen.append(identity)
        return identity == first

    class StopAfterTwoTargets:
        def is_set(self):
            return len(seen) >= 2

        def wait(self, timeout):
            waits.append(timeout)

    monkeypatch.setattr(dispatcher, "dispatch_one", dispatch)
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", lambda *a, **k: False)
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_orphaned_initial_outbox", lambda *a, **k: 0)
    dispatcher.run_dispatch_loop(
        object(),
        (),
        "dispatcher",
        lambda _: None,
        StopAfterTwoTargets(),
        refresh_targets=refresh,
    )

    assert seen == [first, second]
    assert refreshes == 3
    assert waits == [dispatcher.ERROR_RETRY_SECONDS]


def test_dispatch_loop_recovers_after_initial_discovery_failure(monkeypatch):
    target = WorkspaceContext(uuid4(), uuid4())
    seen = []
    waits = []
    refreshes = 0

    def refresh():
        nonlocal refreshes
        refreshes += 1
        if refreshes == 1:
            raise ConnectionError("synthetic initial page failure")
        return (target,)

    class StopAfterTarget:
        def is_set(self):
            return bool(seen)

        def wait(self, timeout):
            waits.append(timeout)

    monkeypatch.setattr(
        dispatcher,
        "dispatch_one",
        lambda _engine, identity, _send, **_kwargs: seen.append(identity) or True,
    )
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", lambda *a, **k: False)
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_orphaned_initial_outbox", lambda *a, **k: 0)
    dispatcher.run_dispatch_loop(
        object(),
        (),
        "dispatcher",
        lambda _: None,
        StopAfterTarget(),
        refresh_targets=refresh,
    )

    assert seen == [target]
    assert refreshes == 2
    assert waits == [dispatcher.ERROR_RETRY_SECONDS]


def test_dispatch_loop_honors_stop_during_discovery_failure_backoff(monkeypatch):
    refresh_calls = 0
    waits = []

    def refresh():
        nonlocal refresh_calls
        refresh_calls += 1
        raise TimeoutError("synthetic persistent outage")

    class StopDuringWait:
        def __init__(self):
            self.stopped = False

        def is_set(self):
            return self.stopped

        def wait(self, timeout):
            waits.append(timeout)
            self.stopped = True

    dispatcher.run_dispatch_loop(
        object(),
        (),
        "dispatcher",
        lambda _: None,
        StopDuringWait(),
        refresh_targets=refresh,
    )

    assert refresh_calls == 1
    assert waits == [dispatcher.ERROR_RETRY_SECONDS]


def test_dispatch_loop_does_not_wait_between_targets_in_one_page(monkeypatch):
    targets = tuple(WorkspaceContext(uuid4(), uuid4()) for _ in range(620))
    seen = []
    waits = []

    class StopAfterEntirePage:
        def is_set(self):
            return len(seen) >= len(targets)

        def wait(self, timeout):
            waits.append(timeout)

    monkeypatch.setattr(
        dispatcher,
        "dispatch_one",
        lambda _engine, identity, _send, **_kwargs: seen.append(identity) or False,
    )
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", lambda *a, **k: False)
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_orphaned_initial_outbox", lambda *a, **k: 0)

    dispatcher.run_dispatch_loop(
        object(),
        targets,
        "dispatcher",
        lambda _: None,
        StopAfterEntirePage(),
    )

    assert seen == list(targets)
    assert waits == []


def test_scan_schedules_survive_cross_page_discovery(monkeypatch):
    first = WorkspaceContext(uuid4(), uuid4())
    second = WorkspaceContext(uuid4(), uuid4())
    pages = iter(((first,), (second,), (first,)))
    times = iter((100.0, 100.1, 100.2))
    dispatched = []
    recovery_scans = []
    monkeypatch.setattr(dispatcher.time, "monotonic", lambda: next(times))
    monkeypatch.setattr(
        dispatcher,
        "dispatch_one",
        lambda _engine, identity, _send, **_kwargs: dispatched.append(identity) or True,
    )
    monkeypatch.setattr(
        dispatcher,
        "schedule_expired_research_deliveries",
        lambda _engine, identity, **_kwargs: recovery_scans.append(identity) or 0,
    )
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", lambda *a, **k: False)
    monkeypatch.setattr(dispatcher, "converge_expired_controlled_runs", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_orphaned_initial_outbox", lambda *a, **k: 0)

    class StopAfterThreeTargets:
        def is_set(self):
            return len(dispatched) >= 3

        def wait(self, timeout):
            pass

    dispatcher.run_dispatch_loop(
        object(),
        (),
        "dispatcher",
        lambda _: None,
        StopAfterThreeTargets(),
        enable_recovery=True,
        refresh_targets=lambda: next(pages),
    )

    assert dispatched == [first, second, first]
    assert recovery_scans == [first, second]


def test_job_discovery_scan_has_an_independent_cadence(monkeypatch):
    first = WorkspaceContext(uuid4(), uuid4())
    second = WorkspaceContext(uuid4(), uuid4())
    research = []
    discovery = []
    monkeypatch.setattr(dispatcher.time, "monotonic", lambda: 100.0)
    monkeypatch.setattr(
        dispatcher,
        "dispatch_one",
        lambda _engine, identity, _send, **_kwargs: research.append(identity) or False,
    )
    monkeypatch.setattr(
        dispatcher,
        "dispatch_one_discovery",
        lambda _engine, identity, _send, **_kwargs: discovery.append(identity) or False,
    )
    stop = type(
        "StopAfterTwoPasses",
        (),
        {"is_set": lambda self: len(research) >= 4, "wait": lambda self, timeout: None},
    )()

    dispatcher.run_dispatch_loop(
        object(),
        (first, second),
        "dispatcher",
        lambda _: None,
        stop,
        send_discovery=lambda _: None,
    )

    assert research == [first, second, first, second]
    assert discovery == [first, second]


def test_job_discovery_failure_does_not_block_learning_delivery(monkeypatch):
    identity = WorkspaceContext(uuid4(), uuid4())
    sent = []
    monkeypatch.setattr(dispatcher, "dispatch_one", lambda *a, **k: False)
    monkeypatch.setattr(
        dispatcher,
        "dispatch_one_discovery",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("discovery unavailable")),
    )
    monkeypatch.setattr(dispatcher, "refresh_due", lambda *a, **k: True)
    stop = type(
        "StopAfterWait",
        (),
        {
            "is_set": lambda self: bool(getattr(self, "_stopped", False)),
            "wait": lambda self, timeout: setattr(self, "_stopped", True),
        },
    )()

    dispatcher.run_dispatch_loop(
        object(),
        identity,
        "dispatcher",
        lambda _: None,
        stop,
        send_learning=sent.append,
    )

    assert sent == [
        {"workspace_id": str(identity.workspace_id), "actor_id": str(identity.actor_id)}
    ]


def test_recovery_scan_runs_at_startup_and_every_fifteen_seconds(monkeypatch):
    scans = []
    clock = iter([100.0, 101.0, 114.9, 115.0, 130.0])
    monkeypatch.setattr(dispatcher.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(
        dispatcher,
        "schedule_expired_research_deliveries",
        lambda *args, **kwargs: scans.append(kwargs),
    )
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_orphaned_initial_outbox", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "dispatch_one", lambda *args, **kwargs: True)
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", lambda *a, **k: False)
    stop = type(
        "Stop",
        (),
        {"is_set": iter([False] * 5 + [True]).__next__},
    )()
    dispatcher.run_dispatch_loop(
        object(),
        WorkspaceContext(uuid4(), uuid4()),
        "d",
        lambda _: None,
        stop,
        enable_recovery=True,
    )
    assert scans == [{"limit": 20}] * 3


def test_dispatch_loop_skips_recovery_scan_by_default(monkeypatch):
    scans = []
    reconciling_scans = []
    stop = type("Stop", (), {"is_set": iter([False, True]).__next__, "wait": lambda *_: None})()
    monkeypatch.setattr(
        dispatcher, "schedule_expired_research_deliveries", lambda *a, **k: scans.append((a, k))
    )
    monkeypatch.setattr(
        dispatcher,
        "close_abandoned_reconciling_tasks",
        lambda *a, **k: reconciling_scans.append((a, k)),
    )
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "dispatch_one", lambda *a, **k: False)
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", lambda *a, **k: False)
    dispatcher.run_dispatch_loop(
        object(), WorkspaceContext(uuid4(), uuid4()), "d", lambda _: None, stop
    )
    assert scans == []
    assert len(reconciling_scans) == 1


def test_dispatch_loop_scans_only_when_explicitly_enabled(monkeypatch):
    scans = []
    stop = type("Stop", (), {"is_set": iter([False, True]).__next__, "wait": lambda *_: None})()
    monkeypatch.setattr(
        dispatcher, "schedule_expired_research_deliveries", lambda *a, **k: scans.append((a, k))
    )
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "dispatch_one", lambda *a, **k: False)
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", lambda *a, **k: False)
    dispatcher.run_dispatch_loop(
        object(),
        WorkspaceContext(uuid4(), uuid4()),
        "d",
        lambda _: None,
        stop,
        enable_recovery=True,
    )
    assert len(scans) == 1


def test_dispatch_loop_round_robins_and_recovers_each_target(monkeypatch):
    first = WorkspaceContext(uuid4(), uuid4())
    second = WorkspaceContext(uuid4(), uuid4())
    calls = []
    scans = []
    outcomes = iter([RuntimeError("revoked"), False, True])

    def dispatch(engine, identity, send, *, owner):
        calls.append((identity, owner))
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    class Stop:
        def __init__(self):
            self.waits = []

        def is_set(self):
            return len(calls) >= 3

        def wait(self, seconds):
            self.waits.append(seconds)

    monkeypatch.setattr(dispatcher, "dispatch_one", dispatch)
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", lambda *a, **k: False)
    monkeypatch.setattr(
        dispatcher,
        "schedule_expired_research_deliveries",
        lambda _, identity, **kwargs: scans.append((identity, kwargs)),
    )
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_orphaned_initial_outbox", lambda *a, **k: 0)
    stop = Stop()
    dispatcher.run_dispatch_loop(
        None, (first, second), "same-process", lambda _: None, stop, enable_recovery=True
    )
    assert [identity for identity, _ in calls] == [first, second, first]
    assert {owner for _, owner in calls} == {"same-process"}
    assert [identity for identity, _ in scans] == [first, second]
    assert stop.waits == [dispatcher.ERROR_RETRY_SECONDS]


def test_dispatcher_main_always_enables_delivery_recovery(monkeypatch):
    import sys
    from types import SimpleNamespace

    captured = {}
    calls = []
    sent = []
    monkeypatch.setattr(dispatcher, "get_settings", lambda: object())
    engine = SimpleNamespace(dispose=lambda: None)
    monkeypatch.setattr(dispatcher, "create_db_engine", lambda _: engine)
    monkeypatch.setattr(dispatcher.signal, "signal", lambda *args: None)

    def capture(*args, **kwargs):
        calls.append((args, kwargs))
        captured.update(kwargs)

    monkeypatch.setattr(dispatcher, "run_dispatch_loop", capture)

    class Celery:
        def send_task(self, *args, **kwargs):
            sent.append((args, kwargs))

    monkeypatch.setitem(sys.modules, "cr_worker.app", SimpleNamespace(app=Celery()))
    dispatcher.main()
    assert calls[0][0][1] == ()
    assert captured["enable_recovery"] is True
    captured["send_discovery"]({"run_id": "test"})
    assert sent[0] == (
        ("cr.jobs.discover",),
        {"args": [{"run_id": "test"}], "queue": "cr-job-discovery", "retry": False},
    )


def test_job_discovery_has_its_own_celery_queue():
    from cr_worker.queues import JOB_DISCOVERY_QUEUE, TASK_ROUTES

    assert TASK_ROUTES["cr.jobs.discover"] == {"queue": JOB_DISCOVERY_QUEUE}
    assert JOB_DISCOVERY_QUEUE == "cr-job-discovery"


def test_target_cache_prunes_only_stale_unprotected_entries():
    stale = WorkspaceContext(uuid4(), uuid4())
    fresh = WorkspaceContext(uuid4(), uuid4())
    current = WorkspaceContext(uuid4(), uuid4())
    protected = WorkspaceContext(uuid4(), uuid4())
    last_seen = {stale: 0.0, fresh: 3900.0, current: 0.0, protected: 0.0}
    caches = [{stale: 1, fresh: 2, current: 3, protected: 4} for _ in range(4)]

    removed = dispatcher._prune_target_caches(
        last_seen,
        {current},
        {protected},
        caches,
        now=4000.0,
        ttl=3600.0,
    )

    assert removed == 1
    assert set(last_seen) == {fresh, current, protected}
    assert all(set(cache) == {fresh, current, protected} for cache in caches)


def test_target_cache_bounds_a_large_expired_batch():
    last_seen = {i: 0.0 for i in range(dispatcher.TARGET_LIMIT + 5)}
    cache = last_seen.copy()
    assert (
        dispatcher._prune_target_caches(last_seen, set(), set(), (cache,), now=3600.0, ttl=3600.0)
        == dispatcher.TARGET_LIMIT
    )
    assert len(last_seen) == 5
    assert cache == last_seen


def test_idle_dispatcher_prunes_expired_targets(monkeypatch):
    target = WorkspaceContext(uuid4(), uuid4())
    pages = iter(((target,), ()))
    clock = iter((1.0, 4000.0))
    monkeypatch.setattr(dispatcher.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(dispatcher, "dispatch_one", lambda *a, **k: True)
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", lambda *a, **k: False)
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_orphaned_initial_outbox", lambda *a, **k: 0)
    prune = dispatcher._prune_target_caches
    removed = []

    def track(*args, **kwargs):
        count = prune(*args, **kwargs)
        removed.append(count)
        return count

    class StopWhenIdle:
        def is_set(self):
            return bool(removed)

        def wait(self, timeout):
            pass

    monkeypatch.setattr(dispatcher, "_prune_target_caches", track)
    dispatcher.run_dispatch_loop(
        object(),
        (),
        "dispatcher",
        lambda _: None,
        StopWhenIdle(),
        refresh_targets=lambda: next(pages),
    )
    assert removed == [1]


def test_dispatch_loop_throttles_target_cache_pruning(monkeypatch):
    targets = [WorkspaceContext(uuid4(), uuid4()) for _ in range(3)]
    pages = iter(((target,) for target in targets))
    clock = iter((300.0, 301.0, 302.0))
    pruned = []
    monkeypatch.setattr(dispatcher.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(
        dispatcher,
        "_prune_target_caches",
        lambda *args, **kwargs: pruned.append(kwargs["now"]) or 0,
    )
    monkeypatch.setattr(dispatcher, "dispatch_one_discovery", lambda *args, **kwargs: False)
    monkeypatch.setattr(dispatcher, "schedule_expired_research_deliveries", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_abandoned_reconciling_tasks", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "classify_abandoned_started_operations", lambda *a, **k: 0)
    monkeypatch.setattr(dispatcher, "close_orphaned_initial_outbox", lambda *a, **k: 0)

    class StopAfterThree:
        def __init__(self):
            self.count = 0

        def is_set(self):
            return len(pruned) >= 1 and self.count >= 3

        def wait(self, timeout):
            pass

    stop = StopAfterThree()

    def count_dispatch(*args, **kwargs):
        stop.count += 1
        return True

    monkeypatch.setattr(dispatcher, "dispatch_one", count_dispatch)
    dispatcher.run_dispatch_loop(
        object(),
        (),
        "dispatcher",
        lambda _: None,
        stop,
        refresh_targets=lambda: next(pages),
    )
    assert pruned == [300.0]
