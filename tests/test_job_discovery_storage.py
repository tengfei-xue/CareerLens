import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from cr_api.main import create_app
from cr_core.config import Settings
from cr_core.personal_export import export_personal_data
from cr_core.profile import ReplaceProfile, replace_profile
from cr_core.roles import list_roles
from cr_core.sources.jobs.automation import ensure_profile_discovery
from cr_core.sources.jobs.model import DiscoveryBatch, JobRecord, JobStatus
from cr_core.sources.jobs.nowcoder import (
    DETAIL_URL,
    NowcoderJobAdapter,
    parse_nowcoder_detail,
)
from cr_core.sources.jobs.storage import (
    JobDiscoveryError,
    JobDismissal,
    claim_discovery_run,
    complete_discovery_run,
    create_discovery_run,
    dispatch_one_discovery,
    ensure_discovery_run,
    fail_discovery_run,
    get_discovery_run,
    get_job_discovery_snapshot,
    get_nowcoder_comparison,
    record_discovered_job,
    save_nowcoder_role,
    set_job_dismissal,
    update_discovery_progress,
)
from cr_core.tenancy import workspace_session
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_database import db as db
from test_roles import new_identity

pytestmark = pytest.mark.integration


def job_record(job_id=475531, *, title="测试开发工程师", company="传音控股", fetched_at=None):
    return JobRecord(
        platform="nowcoder",
        platform_job_id=job_id,
        title=title,
        company=company,
        city="重庆",
        salary=None,
        requirements="熟悉软件测试流程和 Python。",
        duties="负责测试设计与质量保障。",
        career="测试开发",
        source_url=f"https://www.nowcoder.com/jobs/detail/{job_id}",
        fetched_at=fetched_at or datetime.now(UTC),
        deliver_end=datetime.now(UTC) + timedelta(days=7),
        status=JobStatus.ACTIVE,
    )


def start_run(engine, identity, *, request_id=None, query="测试开发", city="重庆"):
    return create_discovery_run(
        engine,
        identity,
        request_id or uuid4(),
        query=query,
        city=city,
        limit=5,
    )


def dispatch_and_claim(engine, identity, run, lease_owner="worker-test"):
    messages = []
    assert dispatch_one_discovery(engine, identity, messages.append, owner="dispatcher-test")
    assert messages == [
        {
            "workspace_id": str(identity.workspace_id),
            "actor_id": str(identity.actor_id),
            "run_id": str(run["id"]),
        }
    ]
    return claim_discovery_run(engine, identity, run["id"], lease_owner)


def test_first_visit_reads_empty_snapshot_without_a_previous_success(db, authenticate_as):
    identity = new_identity(db)
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        research_workspace_id=str(identity.workspace_id),
        research_actor_id=str(identity.actor_id),
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8000") as client:
        response = client.get("/v1/jobs", headers=authenticate_as(identity))
        assert response.status_code == 200, response.text
        platform = response.json()["platforms"][0]
        assert platform["latest_run"] is None
        assert platform["last_success_run"] is None
        assert platform["records"] == []


def test_snapshot_returns_persisted_structured_job_metadata(db):
    identity = new_identity(db)
    run = start_run(db.app, identity)
    dispatch_and_claim(db.app, identity, run)
    record = JobRecord(
        platform="nowcoder",
        platform_job_id=475531,
        title="测试开发工程师",
        company="传音控股",
        city="重庆",
        salary="10-20K x14",
        salary_min=10,
        salary_max=20,
        salary_months=14,
        salary_bucket="10-15K",
        experience="3-5年",
        education="本科",
        industry="互联网",
        company_size="100-499人",
        summary="负责核心服务的开发与稳定性治理。",
        requirements="本科及以上学历，3-5年经验，行业：互联网",
        duties="负责核心服务的开发与稳定性治理。",
        career="测试开发",
        source_url="https://www.nowcoder.com/jobs/detail/475531",
        fetched_at=datetime.now(UTC),
        deliver_end=datetime.now(UTC) + timedelta(days=7),
        status=JobStatus.ACTIVE,
    )
    complete_discovery_run(
        db.app, identity, run["id"], "worker-test", DiscoveryBatch((record,), 1, 0)
    )
    posting = get_job_discovery_snapshot(db.app, identity)["platforms"][0]["records"][0]
    assert (posting["salary_min"], posting["salary_max"], posting["salary_months"]) == (10, 20, 14)
    assert posting["salary_bucket"] == "10-15K"
    assert posting["experience"] == "3-5年"
    assert posting["education"] == "本科"
    assert posting["industry"] == "互联网"
    assert posting["company_size"] == "100-499人"
    assert posting["summary"] == "负责核心服务的开发与稳定性治理。"


def test_job_dismissal_persists_across_reads_and_is_owner_scoped(db):
    identity, other = new_identity(db), new_identity(db)
    for owner in (identity, other):
        run = start_run(db.app, owner)
        dispatch_and_claim(db.app, owner, run)
        complete_discovery_run(
            db.app, owner, run["id"], "worker-test", DiscoveryBatch((job_record(),), 1, 0)
        )

    set_job_dismissal(
        db.app,
        identity,
        JobDismissal(platform="nowcoder", platform_job_id=475531, dismissed=True),
    )
    assert get_job_discovery_snapshot(db.app, identity)["platforms"][0]["records"] == []
    assert len(get_job_discovery_snapshot(db.app, other)["platforms"][0]["records"]) == 1

    exported = json.loads(export_personal_data(db.app, identity))
    assert exported["sections"]["preferences"][0]["job_dismissed"] == ["nowcoder:475531"]

    set_job_dismissal(
        db.app,
        identity,
        JobDismissal(platform="nowcoder", platform_job_id=475531, dismissed=False),
    )
    assert len(get_job_discovery_snapshot(db.app, identity)["platforms"][0]["records"]) == 1


def test_discovery_snapshot_excludes_jobs_already_on_the_active_board(db):
    identity = new_identity(db)
    fetched_at = datetime.now(UTC)
    run = start_run(db.app, identity)
    dispatch_and_claim(db.app, identity, run)
    complete_discovery_run(
        db.app,
        identity,
        run["id"],
        "worker-test",
        DiscoveryBatch((job_record(fetched_at=fetched_at),), 1, 0),
    )
    assert len(get_job_discovery_snapshot(db.app, identity)["platforms"][0]["records"]) == 1

    save_nowcoder_role(db.app, identity, 475531, fetched_at, uuid4())
    assert get_job_discovery_snapshot(db.app, identity)["platforms"][0]["records"] == []


def test_discovery_request_id_is_idempotent_and_binds_inputs(db):
    identity = new_identity(db)
    request_id = uuid4()
    first = create_discovery_run(
        db.app, identity, request_id, query="测试开发", city="重庆", limit=5
    )
    retried = create_discovery_run(
        db.app, identity, request_id, query="测试开发", city="重庆", limit=5
    )
    assert retried["id"] == first["id"]
    assert retried["status"] == "queued"
    with pytest.raises(JobDiscoveryError, match="discovery_in_progress"):
        create_discovery_run(db.app, identity, uuid4(), query="后端开发", city="重庆", limit=5)
    with pytest.raises(JobDiscoveryError, match="request_id_conflict"):
        create_discovery_run(db.app, identity, request_id, query="后端开发", city="重庆", limit=5)


def test_profile_discovery_reuses_an_active_run_and_replaces_old_preferences(db):
    identity = new_identity(db)
    active = ensure_discovery_run(
        db.app,
        identity,
        query="测试开发",
        city="重庆",
        limit=30,
    )
    again = ensure_discovery_run(
        db.app,
        identity,
        query="测试开发",
        city="重庆",
        limit=30,
    )
    assert again["id"] == active["id"]

    changed = ensure_discovery_run(
        db.app,
        identity,
        query="前端工程师",
        city="上海",
        limit=30,
    )
    assert changed["id"] != active["id"]
    old = get_discovery_run(db.app, identity, active["id"])
    assert old["status"] == "failed"
    assert old["error_code"] == "superseded"
    snapshot = get_job_discovery_snapshot(db.app, identity)["platforms"][0]
    assert snapshot["latest_run"]["id"] == changed["id"]
    assert snapshot["latest_run"]["query"] == "前端工程师"


def test_profile_discovery_reuses_a_recent_success_for_identical_preferences(db):
    identity = new_identity(db)
    first = ensure_discovery_run(db.app, identity, query="测试开发", city="重庆", limit=30)
    dispatch_and_claim(db.app, identity, first)
    completed = complete_discovery_run(
        db.app, identity, first["id"], "worker-test", DiscoveryBatch((job_record(),), 1, 0)
    )
    assert completed["status"] == "succeeded"

    reused = ensure_discovery_run(db.app, identity, query="测试开发", city="重庆", limit=30)
    assert reused["id"] == first["id"]
    assert reused["status"] == "succeeded"


def test_profile_discovery_starts_from_profile_backed_direction_without_a_click(db):
    identity = new_identity(db)
    profile = {
        "revision": 1,
        "content": {
            "basics": {
                "summary": "使用 Python 和 FastAPI 开发后端服务，负责 React 页面。",
                "job_city": "重庆",
            },
            "work": [],
            "projects": [],
            "learning": [],
        },
    }

    started = ensure_profile_discovery(db.app, identity, profile)

    assert started is not None
    assert started["status"] == "queued"
    assert started["query"]
    assert started["city"] == "重庆"
    assert started["result_limit"] == 30


def test_job_upsert_is_owner_scoped_and_updates_existing_posting(db):
    identity = new_identity(db)
    other = new_identity(db)
    first = start_run(db.app, identity)
    claimed = dispatch_and_claim(db.app, identity, first)
    assert claimed["query"] == "测试开发"
    done = complete_discovery_run(
        db.app, identity, first["id"], "worker-test", DiscoveryBatch((job_record(),), 1, 0)
    )
    assert done["status"] == "succeeded"

    second = start_run(db.app, identity)
    dispatch_and_claim(db.app, identity, second)
    later = datetime.now(UTC) + timedelta(seconds=1)
    complete_discovery_run(
        db.app,
        identity,
        second["id"],
        "worker-test",
        DiscoveryBatch((job_record(title="测试开发工程师（更新）", fetched_at=later),), 1, 0),
    )
    other_run = start_run(db.app, other)
    dispatch_and_claim(db.app, other, other_run, lease_owner="other-worker")
    complete_discovery_run(
        db.app,
        other,
        other_run["id"],
        "other-worker",
        DiscoveryBatch((job_record(company="其他公司"),), 1, 0),
    )

    own = get_job_discovery_snapshot(db.app, identity)["platforms"][0]
    theirs = get_job_discovery_snapshot(db.app, other)["platforms"][0]
    assert len(own["records"]) == 1
    assert own["records"][0]["title"] == "测试开发工程师（更新）"
    assert own["records"][0]["fetched_at"] == later.isoformat()
    assert len(theirs["records"]) == 1
    assert theirs["records"][0]["company"] == "其他公司"


def test_failed_latest_run_preserves_last_success_and_existing_jobs(db):
    identity = new_identity(db)
    worker_fetched_at = datetime.now(UTC) - timedelta(minutes=5)
    successful = start_run(db.app, identity)
    dispatch_and_claim(db.app, identity, successful)
    complete_discovery_run(
        db.app,
        identity,
        successful["id"],
        "worker-test",
        DiscoveryBatch((job_record(fetched_at=worker_fetched_at),), 1, 0),
    )
    last_success = get_discovery_run(db.app, identity, successful["id"])["finished_at"]

    failed = start_run(db.app, identity, query="测试开发")
    dispatch_and_claim(db.app, identity, failed)
    fail_discovery_run(db.app, identity, failed["id"], "worker-test", "source_unavailable")

    snapshot = get_job_discovery_snapshot(db.app, identity)["platforms"][0]
    assert snapshot["status"] == "temporarily_unavailable"
    assert snapshot["error_code"] == "source_unavailable"
    assert snapshot["last_success_at"] == last_success
    assert len(snapshot["records"]) == 1
    assert snapshot["records"][0]["fetched_at"] == worker_fetched_at.isoformat()

    retry = start_run(db.app, identity, query=failed["query"])
    waiting = get_job_discovery_snapshot(db.app, identity)["platforms"][0]
    assert waiting["status"] == "temporarily_unavailable"
    assert waiting["latest_run"]["status"] == "queued"

    dispatch_and_claim(db.app, identity, retry)
    complete_discovery_run(
        db.app,
        identity,
        retry["id"],
        "worker-test",
        DiscoveryBatch((job_record(title="重试后读取的岗位"),), 1, 0),
    )
    recovered = get_job_discovery_snapshot(db.app, identity)["platforms"][0]
    assert recovered["status"] == "available"
    assert recovered["error_code"] is None
    assert recovered["last_success_run"]["id"] == str(retry["id"])
    assert recovered["records"][0]["title"] == "重试后读取的岗位"


def test_dispatch_publish_failure_leaves_run_retryable(db):
    identity = new_identity(db)
    run = start_run(db.app, identity)

    def fail(_message):
        raise OSError("broker unavailable")

    assert dispatch_one_discovery(db.app, identity, fail, owner="dispatcher-test") is False
    current = get_discovery_run(db.app, identity, run["id"])
    assert current["status"] == "queued"
    assert current["error_code"] == "dispatch_unavailable"


def test_discovery_worker_can_claim_during_dispatch_handoff(db):
    identity = new_identity(db)
    run = start_run(db.app, identity)
    claims = []

    def send(message):
        claims.append(
            claim_discovery_run(
                db.app,
                identity,
                UUID(message["run_id"]),
                "worker-immediate",
            )
        )

    assert dispatch_one_discovery(db.app, identity, send, owner="dispatcher-fast") is True
    assert claims[0] is not None
    current = get_discovery_run(db.app, identity, run["id"])
    assert current["status"] == "running"
    assert current["attempts"] == 1


def test_dispatcher_does_not_republish_a_queued_run_on_every_poll(db):
    identity = new_identity(db)
    run = start_run(db.app, identity)
    messages = []

    assert dispatch_one_discovery(db.app, identity, messages.append, owner="dispatcher-one")
    assert len(messages) == 1
    assert (
        dispatch_one_discovery(db.app, identity, messages.append, owner="dispatcher-two") is False
    )
    assert len(messages) == 1

    with workspace_session(db.app, identity) as session:
        session.execute(
            text("""
            UPDATE job_discovery_runs
            SET published_at=transaction_timestamp()-interval '31 minutes'
            WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
            """),
            {"workspace": identity.workspace_id, "owner": identity.actor_id, "id": run["id"]},
        )
    assert dispatch_one_discovery(db.app, identity, messages.append, owner="dispatcher-three")
    assert len(messages) == 2


def test_dispatcher_requeues_a_run_after_worker_lease_expires(db):
    identity = new_identity(db)
    run = start_run(db.app, identity)
    assert claim_discovery_run(db.app, identity, run["id"], "worker-lost") is not None
    with workspace_session(db.app, identity) as session:
        session.execute(
            text("""
            UPDATE job_discovery_runs SET lease_until=transaction_timestamp()-interval '1 second'
            WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
            """),
            {"workspace": identity.workspace_id, "owner": identity.actor_id, "id": run["id"]},
        )
    messages = []
    assert dispatch_one_discovery(db.app, identity, messages.append, owner="dispatcher-recovery")
    assert messages[0]["run_id"] == run["id"]
    retried = claim_discovery_run(db.app, identity, run["id"], "worker-replacement")
    assert retried["attempts"] == 2


def test_discovery_progress_requires_an_active_worker_lease(db):
    identity = new_identity(db)
    run = start_run(db.app, identity)
    dispatch_and_claim(db.app, identity, run)

    assert update_discovery_progress(db.app, identity, run["id"], "worker-test", 3, 1) is True
    current = get_discovery_run(db.app, identity, run["id"])
    assert current["status"] == "running"
    assert current["scanned_count"] == 3
    assert current["skipped_count"] == 1
    assert current["discovered_count"] == 0

    with workspace_session(db.app, identity) as session:
        session.execute(
            text("""
            UPDATE job_discovery_runs SET lease_until=transaction_timestamp()-interval '1 second'
            WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
            """),
            {"workspace": identity.workspace_id, "owner": identity.actor_id, "id": run["id"]},
        )
    assert update_discovery_progress(db.app, identity, run["id"], "worker-test", 9, 9) is False
    current = get_discovery_run(db.app, identity, run["id"])
    assert current["scanned_count"] == 3
    assert current["skipped_count"] == 1


def test_running_discovery_publishes_a_found_job_before_the_run_finishes(db):
    identity = new_identity(db)
    run = start_run(db.app, identity)
    dispatch_and_claim(db.app, identity, run)

    assert record_discovered_job(db.app, identity, run["id"], "worker-test", job_record()) is True
    assert (
        record_discovered_job(db.app, identity, run["id"], "other-worker", job_record(475532))
        is False
    )

    current = get_discovery_run(db.app, identity, run["id"])
    assert current["status"] == "running"
    assert current["discovered_count"] == 1
    platform = get_job_discovery_snapshot(db.app, identity)["platforms"][0]
    assert [record["platform_job_id"] for record in platform["records"]] == [475531]

    completed = complete_discovery_run(
        db.app,
        identity,
        run["id"],
        "worker-test",
        DiscoveryBatch((job_record(),), 1, 0),
    )
    assert completed["status"] == "succeeded"
    assert completed["discovered_count"] == 1


def test_discovery_progress_ignores_another_worker_or_finished_run(db):
    identity = new_identity(db)
    run = start_run(db.app, identity)
    dispatch_and_claim(db.app, identity, run)

    assert update_discovery_progress(db.app, identity, run["id"], "other-worker", 4, 1) is False
    assert get_discovery_run(db.app, identity, run["id"])["scanned_count"] == 0

    complete_discovery_run(db.app, identity, run["id"], "worker-test", DiscoveryBatch((), 2, 1))
    assert update_discovery_progress(db.app, identity, run["id"], "worker-test", 5, 2) is False
    current = get_discovery_run(db.app, identity, run["id"])
    assert current["status"] == "succeeded"
    assert current["scanned_count"] == 2
    assert current["skipped_count"] == 1


def test_partial_discovery_keeps_last_success_but_reports_partial_status(db):
    identity = new_identity(db)
    successful = start_run(db.app, identity)
    dispatch_and_claim(db.app, identity, successful)
    complete_discovery_run(
        db.app,
        identity,
        successful["id"],
        "worker-test",
        DiscoveryBatch((job_record(),), 1, 0),
    )

    partial = start_run(db.app, identity, query="测试开发高级工程师")
    dispatch_and_claim(db.app, identity, partial)
    complete_discovery_run(
        db.app,
        identity,
        partial["id"],
        "worker-test",
        DiscoveryBatch((job_record(title="测试开发高级工程师"),), 160, 159, True),
    )

    platform = get_job_discovery_snapshot(db.app, identity)["platforms"][0]
    assert platform["status"] == "available"
    assert platform["last_success_at"] is not None
    assert platform["records"]


def test_partial_run_after_success_keeps_new_postings_visible(db):
    identity = new_identity(db)
    successful = start_run(db.app, identity)
    dispatch_and_claim(db.app, identity, successful)
    complete_discovery_run(
        db.app,
        identity,
        successful["id"],
        "worker-test",
        DiscoveryBatch((job_record(),), 1, 0),
    )

    partial = start_run(db.app, identity, query="后端工程师")
    dispatch_and_claim(db.app, identity, partial)
    partial_record = job_record(475532, title="后端工程师")
    complete_discovery_run(
        db.app,
        identity,
        partial["id"],
        "worker-test",
        DiscoveryBatch((partial_record,), 160, 159, True),
    )
    partial_finished_at = get_discovery_run(db.app, identity, partial["id"])["finished_at"]

    platform = get_job_discovery_snapshot(db.app, identity)["platforms"][0]
    visible_ids = {record["platform_job_id"] for record in platform["records"]}
    assert 475532 in visible_ids
    assert 475531 not in visible_ids
    assert platform["last_success_at"] == partial_finished_at
    assert platform["last_success_run"]["status"] == "partial"


def test_new_scan_shows_only_the_fresh_batch(db):
    identity = new_identity(db)
    first = start_run(db.app, identity)
    dispatch_and_claim(db.app, identity, first)
    complete_discovery_run(
        db.app,
        identity,
        first["id"],
        "worker-test",
        DiscoveryBatch((job_record(475521),), 1, 0),
    )

    second = start_run(db.app, identity)
    dispatch_and_claim(db.app, identity, second)
    complete_discovery_run(
        db.app,
        identity,
        second["id"],
        "worker-test",
        DiscoveryBatch((job_record(475522, title="测试开发工程师（新）"),), 160, 159, True),
    )

    platform = get_job_discovery_snapshot(db.app, identity)["platforms"][0]
    assert {record["platform_job_id"] for record in platform["records"]} == {475522}
    assert "discovery_run_id" not in platform["records"][0]


def test_partial_run_without_records_falls_back_to_previous_usable_result(db):
    identity = new_identity(db)
    successful = start_run(db.app, identity)
    dispatch_and_claim(db.app, identity, successful)
    complete_discovery_run(
        db.app,
        identity,
        successful["id"],
        "worker-test",
        DiscoveryBatch((job_record(),), 1, 0),
    )
    success_finished_at = get_discovery_run(db.app, identity, successful["id"])["finished_at"]

    partial = start_run(db.app, identity, query="后端工程师")
    dispatch_and_claim(db.app, identity, partial)
    complete_discovery_run(
        db.app,
        identity,
        partial["id"],
        "worker-test",
        DiscoveryBatch((), 160, 160, True),
    )

    platform = get_job_discovery_snapshot(db.app, identity)["platforms"][0]
    assert [record["platform_job_id"] for record in platform["records"]] == [475531]
    assert platform["last_success_run"]["status"] == "succeeded"
    assert platform["last_success_run"]["id"] == successful["id"]
    assert platform["last_success_at"] == success_finished_at


def test_newer_succeeded_run_without_records_keeps_previous_partial_result(db):
    identity = new_identity(db)
    partial = start_run(db.app, identity, query="后端工程师")
    dispatch_and_claim(db.app, identity, partial)
    complete_discovery_run(
        db.app,
        identity,
        partial["id"],
        "worker-test",
        DiscoveryBatch((job_record(475534, title="部分结果后端工程师"),), 160, 159, True),
    )

    succeeded = start_run(db.app, identity, query="测试开发")
    dispatch_and_claim(db.app, identity, succeeded)
    complete_discovery_run(
        db.app,
        identity,
        succeeded["id"],
        "worker-test",
        DiscoveryBatch((), 1, 0),
    )

    platform = get_job_discovery_snapshot(db.app, identity)["platforms"][0]
    assert [record["platform_job_id"] for record in platform["records"]] == [475534]
    assert platform["last_success_run"]["status"] == "partial"


def test_partial_only_history_still_returns_records(db):
    identity = new_identity(db)
    partial = start_run(db.app, identity)
    dispatch_and_claim(db.app, identity, partial)
    partial_record = job_record(475533, title="仅部分结果岗位")
    complete_discovery_run(
        db.app,
        identity,
        partial["id"],
        "worker-test",
        DiscoveryBatch((partial_record,), 160, 159, True),
    )

    platform = get_job_discovery_snapshot(db.app, identity)["platforms"][0]
    assert [record["platform_job_id"] for record in platform["records"]] == [475533]
    assert platform["last_success_at"] is not None
    assert platform["last_success_run"]["status"] == "partial"
    assert platform["status"] == "available"


def test_nowcoder_save_copies_owner_snapshot_without_replacing_saved_role(db):
    owner, other = new_identity(db), new_identity(db)
    run = start_run(db.app, owner)
    dispatch_and_claim(db.app, owner, run)
    posting = job_record()
    complete_discovery_run(
        db.app,
        owner,
        run["id"],
        "worker-test",
        DiscoveryBatch((posting,), 1, 0),
    )

    replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=0,
            content={"basics": {"summary": "使用 Python 编写自动化测试"}},
        ),
    )
    snapshot = get_job_discovery_snapshot(db.app, owner)["platforms"][0]
    assert snapshot["records"][0]["recommendation_reason"] == {
        "skill": "Python",
        "profile_title": "职业概况",
    }
    assert not get_job_discovery_snapshot(db.app, other)["platforms"][0]["records"]
    preview = get_nowcoder_comparison(db.app, owner, posting.platform_job_id, posting.fetched_at)
    assert preview["profile_revision"] == 1
    assert preview["fetched_at"] == posting.fetched_at.isoformat()
    assert preview["requirements"][0]["status"] == "related_background"
    assert list_roles(db.app, owner) == []
    with pytest.raises(JobDiscoveryError, match="job_posting_not_found"):
        get_nowcoder_comparison(db.app, other, posting.platform_job_id, posting.fetched_at)
    with pytest.raises(JobDiscoveryError, match="job_posting_version_conflict"):
        get_nowcoder_comparison(
            db.app, owner, posting.platform_job_id, posting.fetched_at - timedelta(seconds=1)
        )

    with pytest.raises(JobDiscoveryError, match="job_posting_not_found"):
        save_nowcoder_role(db.app, other, posting.platform_job_id, posting.fetched_at, uuid4())
    with pytest.raises(JobDiscoveryError, match="job_posting_version_conflict"):
        save_nowcoder_role(
            db.app,
            owner,
            posting.platform_job_id,
            posting.fetched_at - timedelta(seconds=1),
            uuid4(),
        )
    role = save_nowcoder_role(db.app, owner, posting.platform_job_id, posting.fetched_at, uuid4())
    assert role["source_kind"] == "platform"
    assert role["source_url"] == posting.source_url
    assert role["discovery_provider"] == "nowcoder"
    assert role["provider_job_id"] == str(posting.platform_job_id)
    assert role["fetched_at"] == posting.fetched_at
    assert role["published_at"] is None
    assert role["availability"] == "listed_at_fetch"
    assert role["description"] == f"任职要求\n{posting.requirements}\n\n岗位职责\n{posting.duties}"
    assert (
        save_nowcoder_role(db.app, owner, posting.platform_job_id, posting.fetched_at, uuid4())
        == role
    )
    assert get_job_discovery_snapshot(db.app, owner)["platforms"][0]["records"] == []

    second_run = start_run(db.app, owner)
    dispatch_and_claim(db.app, owner, second_run)
    complete_discovery_run(
        db.app,
        owner,
        second_run["id"],
        "worker-test",
        DiscoveryBatch((job_record(475532),), 1, 0),
    )

    replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(), expected_revision=1, content={"basics": {"summary": "Java"}}
        ),
    )
    refreshed = get_job_discovery_snapshot(db.app, owner)["platforms"][0]
    assert [record["platform_job_id"] for record in refreshed["records"]] == [475532]
    assert refreshed["records"][0]["recommendation_reason"] is None


@pytest.mark.live_source
def test_live_nowcoder_discovery_persists_a_record_for_refresh(db):
    if os.getenv("run_live_source") != "1":
        pytest.skip("Set run_live_source=1 to read one public Nowcoder detail page")

    async def sample_live_job():
        adapter = NowcoderJobAdapter()
        for job_id in (await adapter._job_ids())[:10]:
            record = parse_nowcoder_detail(
                await adapter._fetch(DETAIL_URL.format(job_id=job_id)), job_id
            )
            if record is not None and record.status is not JobStatus.EXPIRED:
                return record
        pytest.fail("live Nowcoder sitemap returned no readable active job")

    sample = asyncio.run(sample_live_job())
    query = sample.title
    city = next(part.strip() for part in sample.city.split("/") if part.strip())

    identity = new_identity(db)
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        local_research_api_enabled=True,
        research_workspace_id=str(identity.workspace_id),
        research_actor_id=str(identity.actor_id),
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8000") as client:
        created = client.post(
            "/v1/jobs/discover",
            json={"request_id": str(uuid4()), "query": query, "city": city, "limit": 1},
            headers={
                "Origin": "http://127.0.0.1:3000",
                "Sec-Fetch-Site": "same-site",
            },
        )
        assert created.status_code == 202, created.text
        run_id = created.json()["id"]

        run = get_discovery_run(db.app, identity, run_id)
        assert run is not None
        dispatch_and_claim(db.app, identity, run)
        batch = asyncio.run(NowcoderJobAdapter().discover(query, city, 1))
        assert batch.records, "live Nowcoder query returned no matching public job"

        complete_discovery_run(
            db.app,
            identity,
            run_id,
            "worker-test",
            batch,
        )

        refreshed = client.get("/v1/jobs")
        assert refreshed.status_code == 200, refreshed.text
        platform = refreshed.json()["platforms"][0]
        assert platform["latest_run"]["status"] == "succeeded"
        assert len(platform["records"]) >= 1
        assert platform["records"][0]["platform"] == "nowcoder"
        assert platform["records"][0]["company"]
