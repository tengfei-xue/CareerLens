from functools import lru_cache
from uuid import UUID, uuid4

from cr_core.config import get_settings
from cr_core.database import create_db_engine
from cr_core.learning_refresh import refresh
from cr_core.research.tasks import ResearchTaskError, claim_run, fail_expired_run
from cr_core.sources.jobs.nowcoder import NowcoderJobAdapter, PlatformUnavailable
from cr_core.sources.jobs.storage import (
    JobDiscoveryError,
    claim_discovery_run,
    complete_discovery_run,
    fail_discovery_run,
    recent_nowcoder_job_ids,
    update_discovery_progress,
)
from cr_core.tenancy import WorkspaceContext, personal_data_operation, require_application_role
from sqlalchemy import text

from cr_worker.app import app


@lru_cache
def engine():
    return create_db_engine(get_settings())


@app.task(name="cr.learning.refresh", acks_late=True, ignore_result=True)
@personal_data_operation()
def refresh_learning_resources(payload: dict) -> str:
    if not isinstance(payload, dict) or set(payload) != {"workspace_id", "actor_id"}:
        raise ValueError("Invalid learning refresh message")
    try:
        identity = WorkspaceContext(UUID(payload["workspace_id"]), UUID(payload["actor_id"]))
    except (TypeError, ValueError, AttributeError):
        raise ValueError("Invalid learning refresh identity") from None
    return refresh(engine(), identity)


@app.task(bind=True, name="cr.infrastructure.check", max_retries=1)
def infrastructure_check(self, check_id: str, mode: str = "success") -> dict:
    """Synthetic local diagnostic only. PostgreSQL records the authoritative outcome."""
    check_id = str(UUID(check_id))
    if mode not in {"success", "retry_once", "fail"}:
        raise ValueError("Unknown infrastructure diagnostic mode")
    status = (
        "retry"
        if mode == "retry_once" and self.request.retries == 0
        else ("failed" if mode == "fail" else "succeeded")
    )
    with engine().begin() as conn:
        require_application_role(conn)
        conn.execute(
            text("""
            INSERT INTO infrastructure_checks (id, status, attempts)
            VALUES (:id, :status, 1)
            ON CONFLICT (id) DO UPDATE SET status=EXCLUDED.status,
                attempts=infrastructure_checks.attempts+1, updated_at=now()
        """),
            {"id": UUID(check_id), "status": status},
        )
    if status == "retry":
        raise self.retry(exc=RuntimeError("Synthetic transient diagnostic failure"), countdown=1)
    if status == "failed":
        raise ValueError("Synthetic terminal diagnostic failure")
    return {"check_id": check_id, "status": status}


@app.task(
    bind=True,
    name="cr.research.run",
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=5,
)
def research_run(self, payload: dict) -> dict:
    """Claim one durable run; the ledger, not Celery results, is authoritative."""
    from cr_core.research.workflow import execute_claimed_run

    initial_keys = {"workspace_id", "actor_id", "task_id", "run_id", "generation"}
    if not isinstance(payload, dict) or set(payload) not in (
        initial_keys,
        initial_keys | {"resume_no"},
        initial_keys | {"delivery_no"},
        initial_keys | {"resume_no", "delivery_no"},
    ):
        raise ResearchTaskError("invalid_message")
    resume_no = payload.get("resume_no", 0)
    if type(resume_no) is not int or resume_no < 0 or ("resume_no" in payload and resume_no == 0):
        raise ResearchTaskError("invalid_message")
    delivery_no = payload.get("delivery_no", 0)
    if (
        type(delivery_no) is not int
        or delivery_no < 0
        or ("delivery_no" in payload and delivery_no == 0)
    ):
        raise ResearchTaskError("invalid_message")
    identity = WorkspaceContext(UUID(payload["workspace_id"]), UUID(payload["actor_id"]))
    run_id = UUID(payload["run_id"])
    task_id = UUID(payload["task_id"])
    if int(payload["generation"]) < 1:
        raise ResearchTaskError("invalid_message")
    owner = f"{self.request.hostname or 'worker'}:{uuid4()}"
    try:
        lease = claim_run(
            engine(),
            identity,
            run_id,
            owner,
            expected_task_id=task_id,
            expected_generation=int(payload["generation"]),
            expected_resume_no=resume_no,
            expected_delivery_no=delivery_no,
        )
    except ResearchTaskError as exc:
        if exc.code == "run_fenced" and self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=30)
        if exc.code == "run_fenced":
            fail_expired_run(
                engine(),
                identity,
                run_id,
                expected_task_id=task_id,
                expected_generation=int(payload["generation"]),
                expected_resume_no=resume_no,
                expected_delivery_no=delivery_no,
            )
        raise
    return execute_claimed_run(engine(), identity, lease)


@app.task(
    bind=True,
    name="cr.jobs.discover",
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=0,
)
@personal_data_operation()
def discover_jobs(self, payload: dict) -> dict:
    """Run one durable public-job discovery; PostgreSQL owns the status."""
    import asyncio

    if not isinstance(payload, dict) or set(payload) != {"workspace_id", "actor_id", "run_id"}:
        raise JobDiscoveryError("invalid_message")
    try:
        identity = WorkspaceContext(UUID(payload["workspace_id"]), UUID(payload["actor_id"]))
        run_id = UUID(payload["run_id"])
    except (TypeError, ValueError):
        raise JobDiscoveryError("invalid_message") from None
    lease_owner = f"{self.request.hostname or 'worker'}:{uuid4()}"
    run = claim_discovery_run(engine(), identity, run_id, lease_owner)
    if run is None:
        return {"run_id": str(run_id), "status": "not_claimed"}

    def report_progress(scanned: int, skipped: int) -> None:
        try:
            update_discovery_progress(engine(), identity, run_id, lease_owner, scanned, skipped)
        except Exception:
            pass

    try:
        if run["platform"] != "nowcoder":
            raise PlatformUnavailable("platform_retired")
        adapter = NowcoderJobAdapter()
        known_job_ids = recent_nowcoder_job_ids(engine(), identity)
        batch = asyncio.run(
            adapter.discover(
                run["query"],
                run["city"],
                run["result_limit"],
                progress=report_progress,
                skip_job_ids=known_job_ids,
            )
        )
        result = complete_discovery_run(engine(), identity, run_id, lease_owner, batch)
        return {"run_id": str(run_id), "status": result["status"]}
    except PlatformUnavailable as exc:
        result = fail_discovery_run(engine(), identity, run_id, lease_owner, exc.reason)
        return {"run_id": str(run_id), "status": result["status"], "error": result["error_code"]}
    except JobDiscoveryError:
        raise
    except Exception:
        fail_discovery_run(engine(), identity, run_id, lease_owner, "source_unavailable")
        raise
