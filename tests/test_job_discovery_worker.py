import importlib
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from cr_core.sources.jobs.model import DiscoveryBatch, JobRecord, JobStatus
from cr_core.sources.jobs.nowcoder import PlatformUnavailable
from cr_core.sources.jobs.storage import JobDiscoveryError
from cr_core.tenancy import WorkspaceContext


def payload():
    identity = WorkspaceContext(uuid4(), uuid4())
    return identity, {
        "workspace_id": str(identity.workspace_id),
        "actor_id": str(identity.actor_id),
        "run_id": str(uuid4()),
    }


def record():
    return JobRecord(
        platform="nowcoder",
        platform_job_id=475531,
        title="测试开发工程师",
        company="传音控股",
        city="重庆",
        salary=None,
        requirements="熟悉 Python 测试。",
        duties="负责测试设计。",
        career="测试开发",
        source_url="https://www.nowcoder.com/jobs/detail/475531",
        fetched_at=datetime.now(UTC),
        deliver_end=None,
        status=JobStatus.UNKNOWN,
    )


@pytest.fixture
def worker_tasks(monkeypatch):
    monkeypatch.setenv("database_url", "postgresql://synthetic:synthetic@127.0.0.1:1/cr")
    monkeypatch.setenv("redis_url", "redis://127.0.0.1:1/0")
    monkeypatch.setenv("minio_endpoint", "http://127.0.0.1:1")
    monkeypatch.setenv("minio_access_key", "synthetic")
    monkeypatch.setenv("minio_secret_key", "synthetic")
    return importlib.import_module("cr_worker.tasks")


def test_worker_claims_once_and_persists_adapter_result(monkeypatch, worker_tasks):
    identity, message = payload()
    run_id = message["run_id"]
    claimed = []
    completed = []
    monkeypatch.setattr(worker_tasks, "engine", lambda: object())

    monkeypatch.setattr(
        worker_tasks,
        "claim_discovery_run",
        lambda _e, actor, rid, lease: (
            claimed.append((actor, rid, lease))
            or {
                "platform": "nowcoder",
                "query": "测试开发",
                "city": "重庆",
                "result_limit": 5,
            }
        ),
    )

    class Adapter:
        def __init__(self):
            pass

        async def discover(
            self,
            query,
            city,
            limit,
            *,
            refresh_index=0,
            progress=None,
            recorded=None,
            skip_job_ids=None,
        ):
            assert (query, city, limit) == ("测试开发", "重庆", 5)
            assert refresh_index == 0
            assert skip_job_ids is None
            result = record()
            return DiscoveryBatch((result,), 1, 0)

    monkeypatch.setattr(worker_tasks, "NowcoderJobAdapter", Adapter)
    monkeypatch.setattr(
        worker_tasks,
        "complete_discovery_run",
        lambda _e, actor, rid, lease, batch: (
            completed.append((actor, rid, lease, batch)) or {"status": "succeeded"}
        ),
    )
    result = worker_tasks.discover_jobs.run(message)
    assert result == {"run_id": run_id, "status": "succeeded"}
    assert claimed[0][0] == identity
    assert str(claimed[0][1]) == run_id
    assert len(completed) == 1 and completed[0][0] == identity
    assert completed[0][3].records[0].platform_job_id == 475531


def test_worker_releases_failure_as_a_persisted_platform_state(monkeypatch, worker_tasks):
    identity, message = payload()
    failures = []
    monkeypatch.setattr(worker_tasks, "engine", lambda: object())
    monkeypatch.setattr(
        worker_tasks,
        "claim_discovery_run",
        lambda *_: {
            "platform": "nowcoder",
            "query": "测试开发",
            "city": "重庆",
            "result_limit": 5,
        },
    )

    class Adapter:
        def __init__(self):
            pass

        async def discover(self, *_, **__):
            raise PlatformUnavailable("robots_unavailable")

    monkeypatch.setattr(worker_tasks, "NowcoderJobAdapter", Adapter)
    monkeypatch.setattr(
        worker_tasks,
        "fail_discovery_run",
        lambda _e, actor, rid, lease, code: (
            failures.append((actor, rid, lease, code)) or {"status": "failed", "error_code": code}
        ),
    )
    result = worker_tasks.discover_jobs.run(message)
    assert result == {
        "run_id": message["run_id"],
        "status": "failed",
        "error": "robots_unavailable",
    }
    assert failures[0][0] == identity
    assert failures[0][3] == "robots_unavailable"


def test_worker_rejects_message_with_caller_supplied_fields(worker_tasks):
    _, message = payload()
    with pytest.raises(JobDiscoveryError, match="invalid_message"):
        worker_tasks.discover_jobs.run({**message, "query": "client supplied"})


def test_worker_retires_already_queued_boss_run_without_fetching(monkeypatch, worker_tasks):
    _, message = payload()
    monkeypatch.setattr(worker_tasks, "engine", lambda: object())
    monkeypatch.setattr(
        worker_tasks,
        "claim_discovery_run",
        lambda *_: {
            "platform": "zhipin",
            "query": "testing",
            "city": "Shanghai",
            "result_limit": 5,
        },
    )

    def unexpected_adapter():
        pytest.fail("Retired jobs must not construct a network adapter")

    monkeypatch.setattr(worker_tasks, "ZhipinJobAdapter", unexpected_adapter, raising=False)
    monkeypatch.setattr(worker_tasks, "NowcoderJobAdapter", unexpected_adapter)
    monkeypatch.setattr(
        worker_tasks,
        "fail_discovery_run",
        lambda _e, _actor, _rid, _lease, code: {"status": "failed", "error_code": code},
    )
    assert worker_tasks.discover_jobs.run(message) == {
        "run_id": message["run_id"],
        "status": "failed",
        "error": "platform_retired",
    }
