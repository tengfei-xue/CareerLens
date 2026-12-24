from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import func, text
from sqlalchemy.engine import Engine

from cr_core.models import UserPreference
from cr_core.preferences import PreferenceConflict, _locked_preferences
from cr_core.preparation import compare_profile_requirements, recommendation_reasons
from cr_core.profile import get_profile
from cr_core.role_discovery import save_discovered_role
from cr_core.sources.jobs.model import DiscoveryBatch
from cr_core.sources.jobs.nowcoder import matches_job_search, requested_experience
from cr_core.tenancy import WorkspaceContext, personal_data_operation, workspace_session

_LEASE_SECONDS = 1500
_DISPATCH_LEASE_SECONDS = 30
_DISPATCH_REPUBLISH_SECONDS = 1800
_RECENT_JOB_HOURS = 6
_ERROR_CODES = frozenset(
    {
        "source_unavailable",
        "source_timeout",
        "source_rate_limited",
        "invalid_sitemap",
        "empty_sitemap",
        "robots_unavailable",
        "robots_disallowed",
        "unsafe_address",
        "redirect_denied",
        "invalid_content_type",
        "response_too_large",
        "platform_retired",
        "worker_lease_expired",
        "dispatch_unavailable",
    }
)


class JobDiscoveryError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class JobDismissal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    platform: Literal["nowcoder"]
    platform_job_id: StrictInt = Field(ge=1, le=999_999_999_999)
    dismissed: bool


@personal_data_operation()
def set_job_dismissal(engine: Engine, identity: WorkspaceContext, payload: JobDismissal) -> None:
    key = f"{payload.platform}:{payload.platform_job_id}"
    with workspace_session(engine, identity) as session:
        row = _locked_preferences(session, identity)
        dismissed = set(row.job_dismissed) if row else set()
        if payload.dismissed == (key in dismissed):
            return
        if payload.dismissed:
            if len(dismissed) >= 1000:
                raise JobDiscoveryError("dismissal_limit")
            dismissed.add(key)
        else:
            dismissed.remove(key)
        if row is None:
            row = UserPreference(
                workspace_id=identity.workspace_id,
                owner_id=identity.actor_id,
                revision=1,
                time_budget_seconds=600,
                timezone="Asia/Shanghai",
            )
            session.add(row)
        else:
            if row.revision >= 100001:
                raise PreferenceConflict("preferences_revision_conflict")
            row.revision += 1
            row.updated_at = func.now()
        row.job_dismissed = sorted(dismissed)


def _current_nowcoder_posting(
    engine: Engine, identity: WorkspaceContext, job_id: int, fetched_at: datetime
):
    with workspace_session(engine, identity, read_only=True) as session:
        posting = (
            session.execute(
                text("""
                SELECT title, company, city, requirements, duties, source_url, fetched_at
                FROM job_postings
                WHERE workspace_id=:workspace AND owner_id=:owner AND platform='nowcoder'
                  AND platform_job_id=:job_id AND status <> 'expired'
                  AND (deliver_end IS NULL OR deliver_end > transaction_timestamp())
                """),
                {"workspace": identity.workspace_id, "owner": identity.actor_id, "job_id": job_id},
            )
            .mappings()
            .one_or_none()
        )
    if posting is None:
        raise JobDiscoveryError("job_posting_not_found")
    if posting["fetched_at"] != fetched_at:
        raise JobDiscoveryError("job_posting_version_conflict")
    return posting


def _posting_description(posting) -> str:
    requirements = posting["requirements"]
    if len(requirements) <= 12000 - len("任职要求\n"):
        requirements = "任职要求\n" + requirements
    duties_heading = "\n\n岗位职责\n"
    remaining = 12000 - len(requirements) - len(duties_heading)
    description = requirements
    if remaining > 0:
        description += duties_heading + posting["duties"][:remaining]
    return description


@personal_data_operation()
def get_nowcoder_comparison(
    engine: Engine, identity: WorkspaceContext, job_id: int, fetched_at: datetime
) -> dict:
    posting = _current_nowcoder_posting(engine, identity, job_id, fetched_at)
    profile = get_profile(engine, identity)
    requirements, _ = compare_profile_requirements(profile, _posting_description(posting))
    return {
        "job_id": job_id,
        "fetched_at": posting["fetched_at"].isoformat(),
        "profile_revision": profile["revision"],
        "requirements": requirements,
    }


@personal_data_operation()
def save_nowcoder_role(
    engine: Engine, identity: WorkspaceContext, job_id: int, fetched_at: datetime, request_id: UUID
) -> dict:
    posting = _current_nowcoder_posting(engine, identity, job_id, fetched_at)
    return save_discovered_role(
        engine,
        identity,
        {
            "title": posting["title"],
            "company": posting["company"],
            "location": posting["city"][:120] or None,
            "source_url": posting["source_url"],
            "provider": "nowcoder",
            "provider_id": str(job_id),
            "fetched_at": posting["fetched_at"].isoformat(),
            "availability": "listed_at_fetch",
            "description": _posting_description(posting),
        },
        request_id,
    )


def _input_digest(platform: str, query: str, city: str | None, limit: int) -> str:
    encoded = json.dumps(
        {"platform": platform, "query": query, "city": city, "limit": limit},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _run_view(row) -> dict:
    result = dict(row)
    for key in ("id", "workspace_id", "owner_id", "request_id"):
        result[key] = str(result[key])
    for key in ("created_at", "started_at", "finished_at", "updated_at"):
        value = result[key]
        result[key] = value.isoformat() if value is not None else None
    return result


def _upsert_job_posting(session, identity: WorkspaceContext, record, run_id) -> None:
    session.execute(
        text("""
        INSERT INTO job_postings
            (id,workspace_id,owner_id,platform,platform_job_id,title,company,city,salary,
             salary_min,salary_max,salary_months,salary_bucket,experience,education,industry,
             company_size,summary,requirements,duties,career,source_url,fetched_at,deliver_end,
             status,updated_at,discovery_run_id)
        VALUES (:id,:workspace,:owner,:platform,:platform_job_id,:title,:company,:city,
                :salary,:salary_min,:salary_max,:salary_months,:salary_bucket,:experience,
                :education,:industry,:company_size,:summary,:requirements,:duties,:career,
                :source_url,:fetched_at,:deliver_end,:status,transaction_timestamp(),:run_id)
        ON CONFLICT (workspace_id,owner_id,platform,platform_job_id) DO UPDATE SET
            title=EXCLUDED.title,company=EXCLUDED.company,city=EXCLUDED.city,
            salary=EXCLUDED.salary,salary_min=EXCLUDED.salary_min,
            salary_max=EXCLUDED.salary_max,salary_months=EXCLUDED.salary_months,
            salary_bucket=EXCLUDED.salary_bucket,experience=EXCLUDED.experience,
            education=EXCLUDED.education,industry=EXCLUDED.industry,
            company_size=EXCLUDED.company_size,summary=EXCLUDED.summary,
            requirements=EXCLUDED.requirements,duties=EXCLUDED.duties,
            career=EXCLUDED.career,source_url=EXCLUDED.source_url,
            fetched_at=EXCLUDED.fetched_at,deliver_end=EXCLUDED.deliver_end,
            status=EXCLUDED.status,discovery_run_id=EXCLUDED.discovery_run_id,
            updated_at=EXCLUDED.updated_at
        """),
        {
            "id": uuid4(),
            "workspace": identity.workspace_id,
            "owner": identity.actor_id,
            "platform": record.platform,
            "platform_job_id": record.platform_job_id,
            "title": record.title,
            "company": record.company,
            "city": record.city,
            "salary": record.salary,
            "salary_min": record.salary_min,
            "salary_max": record.salary_max,
            "salary_months": record.salary_months,
            "salary_bucket": record.salary_bucket,
            "experience": record.experience,
            "education": record.education,
            "industry": record.industry,
            "company_size": record.company_size,
            "summary": record.summary,
            "requirements": record.requirements,
            "duties": record.duties,
            "career": record.career,
            "source_url": record.source_url,
            "fetched_at": record.fetched_at,
            "deliver_end": record.deliver_end,
            "status": record.status.value,
            "run_id": run_id,
        },
    )


@personal_data_operation()
def create_discovery_run(
    engine: Engine,
    identity: WorkspaceContext,
    request_id: UUID,
    *,
    query: str,
    city: str | None,
    limit: int,
    platform: str = "nowcoder",
) -> dict:
    query = query.strip() if isinstance(query, str) else ""
    city = city.strip() if isinstance(city, str) else None
    if platform != "nowcoder":
        raise JobDiscoveryError("invalid_platform")
    if not query or len(query) > 120 or (city is not None and (not city or len(city) > 120)):
        raise JobDiscoveryError("invalid_query")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise JobDiscoveryError("invalid_limit")
    digest = _input_digest(platform, query, city, limit)
    with workspace_session(engine, identity) as session:
        session.execute(
            text("""
            SELECT pg_advisory_xact_lock(hashtextextended(:owner_key, 1397312841))
            """),
            {"owner_key": f"{identity.workspace_id}:{identity.actor_id}"},
        )
        row = (
            session.execute(
                text("""
            INSERT INTO job_discovery_runs
                (id,workspace_id,owner_id,request_id,platform,query,city,result_limit,input_sha256,status)
            VALUES (:id,:workspace,:owner,:request,:platform,:query,:city,:limit,:digest,'queued')
            ON CONFLICT (workspace_id,owner_id,request_id) DO NOTHING
            RETURNING id,workspace_id,owner_id,request_id,platform,query,city,result_limit,
                status,error_code,scanned_count,skipped_count,discovered_count,attempts,
                created_at,started_at,finished_at,updated_at,published_at
            """),
                {
                    "id": uuid4(),
                    "workspace": identity.workspace_id,
                    "owner": identity.actor_id,
                    "request": request_id,
                    "platform": platform,
                    "query": query,
                    "city": city,
                    "limit": limit,
                    "digest": digest,
                },
            )
            .mappings()
            .first()
        )
        if row is None:
            row = (
                session.execute(
                    text("""
                SELECT id,workspace_id,owner_id,request_id,platform,query,city,result_limit,
                    status,error_code,scanned_count,skipped_count,discovered_count,attempts,
                    created_at,started_at,finished_at,updated_at,input_sha256,published_at
                FROM job_discovery_runs
                WHERE workspace_id=:workspace AND owner_id=:owner AND request_id=:request
                """),
                    {
                        "workspace": identity.workspace_id,
                        "owner": identity.actor_id,
                        "request": request_id,
                    },
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise JobDiscoveryError("request_conflict")
            if row["input_sha256"] != digest:
                raise JobDiscoveryError("request_id_conflict")
            if row["status"] == "queued" and row.get("published_at") is None:
                session.execute(
                    text(
                        """
                        UPDATE job_discovery_runs
                        SET lease_owner=NULL,lease_until=NULL
                        WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
                          AND status='queued' AND published_at IS NULL
                        """
                    ),
                    {
                        "workspace": identity.workspace_id,
                        "owner": identity.actor_id,
                        "id": row["id"],
                    },
                )
        else:
            active = session.execute(
                text("""
                SELECT id FROM job_discovery_runs
                WHERE workspace_id=:workspace AND owner_id=:owner
                  AND status IN ('queued','running') AND id<>:new_id
                LIMIT 1
                """),
                {
                    "workspace": identity.workspace_id,
                    "owner": identity.actor_id,
                    "new_id": row["id"],
                },
            ).first()
            if active is not None:
                raise JobDiscoveryError("discovery_in_progress")
        return _run_view(row)


@personal_data_operation()
def ensure_discovery_run(
    engine: Engine,
    identity: WorkspaceContext,
    *,
    query: str,
    city: str | None,
    limit: int,
    platform: str = "nowcoder",
) -> dict:
    """Reuse an in-flight/recent search, or start the search for current preferences.

    Profile saves call this outside the request's critical response path. A changed
    direction or city supersedes the user's old active run so stale preferences
    cannot block the new search.
    """
    query = query.strip() if isinstance(query, str) else ""
    city = city.strip() if isinstance(city, str) else None
    if city == "":
        city = None
    if platform != "nowcoder":
        raise JobDiscoveryError("invalid_platform")
    if not query or len(query) > 120 or (city is not None and len(city) > 120):
        raise JobDiscoveryError("invalid_query")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise JobDiscoveryError("invalid_limit")
    digest = _input_digest(platform, query, city, limit)
    with workspace_session(engine, identity) as session:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:owner_key, 1397312841))"),
            {"owner_key": f"{identity.workspace_id}:{identity.actor_id}"},
        )
        active = (
            session.execute(
                text("""
                SELECT id,query,city FROM job_discovery_runs
                WHERE workspace_id=:workspace AND owner_id=:owner
                  AND status IN ('queued','running')
                ORDER BY created_at DESC,id DESC
                FOR UPDATE
                """),
                {"workspace": identity.workspace_id, "owner": identity.actor_id},
            )
            .mappings()
            .all()
        )
        for row in active:
            if row["query"] == query and row["city"] == city:
                return _run_view(
                    session.execute(
                        text("""
                        SELECT id,workspace_id,owner_id,request_id,platform,query,city,result_limit,
                            status,error_code,scanned_count,skipped_count,discovered_count,attempts,
                            created_at,started_at,finished_at,updated_at,published_at
                        FROM job_discovery_runs
                        WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
                        """),
                        {
                            "workspace": identity.workspace_id,
                            "owner": identity.actor_id,
                            "id": row["id"],
                        },
                    )
                    .mappings()
                    .one()
                )
        if active:
            session.execute(
                text("""
                UPDATE job_discovery_runs
                SET status='failed',error_code='superseded',lease_owner=NULL,lease_until=NULL,
                    finished_at=transaction_timestamp(),updated_at=transaction_timestamp()
                WHERE workspace_id=:workspace AND owner_id=:owner
                  AND status IN ('queued','running')
                """),
                {"workspace": identity.workspace_id, "owner": identity.actor_id},
            )
        recent = (
            session.execute(
                text("""
                SELECT id,workspace_id,owner_id,request_id,platform,query,city,result_limit,
                    status,error_code,scanned_count,skipped_count,discovered_count,attempts,
                    created_at,started_at,finished_at,updated_at,published_at
                FROM job_discovery_runs
                WHERE workspace_id=:workspace AND owner_id=:owner
                  AND platform=:platform AND query=:query
                  AND city IS NOT DISTINCT FROM :city
                  AND status IN ('succeeded','partial')
                  AND finished_at>transaction_timestamp()-make_interval(hours=>:hours)
                ORDER BY finished_at DESC,id DESC
                LIMIT 1
                """),
                {
                    "workspace": identity.workspace_id,
                    "owner": identity.actor_id,
                    "platform": platform,
                    "query": query,
                    "city": city,
                    "hours": _RECENT_JOB_HOURS,
                },
            )
            .mappings()
            .one_or_none()
        )
        if recent is not None:
            return _run_view(recent)
        row = (
            session.execute(
                text("""
                INSERT INTO job_discovery_runs
                    (id,workspace_id,owner_id,request_id,platform,query,city,result_limit,
                     input_sha256,status)
                VALUES (:id,:workspace,:owner,:request,:platform,:query,:city,:limit,
                        :digest,'queued')
                RETURNING id,workspace_id,owner_id,request_id,platform,query,city,result_limit,
                    status,error_code,scanned_count,skipped_count,discovered_count,attempts,
                    created_at,started_at,finished_at,updated_at,published_at
                """),
                {
                    "id": uuid4(),
                    "workspace": identity.workspace_id,
                    "owner": identity.actor_id,
                    "request": uuid4(),
                    "platform": platform,
                    "query": query,
                    "city": city,
                    "limit": limit,
                    "digest": digest,
                },
            )
            .mappings()
            .one()
        )
        return _run_view(row)


@personal_data_operation()
def dispatch_one_discovery(engine: Engine, identity: WorkspaceContext, send, *, owner: str) -> bool:
    if not owner or len(owner) > 160:
        raise ValueError("invalid dispatcher owner")
    message = None
    run_id = None
    with workspace_session(engine, identity) as session:
        session.execute(
            text("""
            UPDATE job_discovery_runs
            SET status='queued',published_at=NULL,lease_owner=NULL,lease_until=NULL,
                error_code='worker_lease_expired',updated_at=transaction_timestamp()
            WHERE workspace_id=:workspace AND owner_id=:owner AND status='running'
              AND lease_until<=transaction_timestamp()
            """),
            {"workspace": identity.workspace_id, "owner": identity.actor_id},
        )
        row = session.execute(
            text("""
            SELECT id FROM job_discovery_runs
            WHERE workspace_id=:workspace AND owner_id=:owner AND status='queued'
              AND (published_at IS NULL OR
                   published_at<transaction_timestamp()-make_interval(secs=>:republish_after))
              AND (lease_until IS NULL OR lease_until<=transaction_timestamp())
            ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT 1
            """),
            {
                "workspace": identity.workspace_id,
                "owner": identity.actor_id,
                "republish_after": _DISPATCH_REPUBLISH_SECONDS,
            },
        ).first()
        if row is None:
            return False
        run_id = row.id
        session.execute(
            text("""
            UPDATE job_discovery_runs
            SET lease_owner=:dispatcher,lease_until=transaction_timestamp()+make_interval(secs=>:lease),
                published_at=transaction_timestamp(),error_code=NULL,
                updated_at=transaction_timestamp()
            WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
            """),
            {
                "dispatcher": owner,
                "lease": _DISPATCH_LEASE_SECONDS,
                "workspace": identity.workspace_id,
                "owner": identity.actor_id,
                "id": run_id,
            },
        )
        message = {
            "workspace_id": str(identity.workspace_id),
            "actor_id": str(identity.actor_id),
            "run_id": str(run_id),
        }
    try:
        send(message)
    except Exception:
        with workspace_session(engine, identity) as session:
            session.execute(
                text("""
                UPDATE job_discovery_runs
                SET lease_owner=NULL,lease_until=NULL,published_at=NULL,
                    error_code='dispatch_unavailable',
                    updated_at=transaction_timestamp()
                WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
                  AND status='queued' AND lease_owner=:dispatcher
                """),
                {
                    "workspace": identity.workspace_id,
                    "owner": identity.actor_id,
                    "id": run_id,
                    "dispatcher": owner,
                },
            )
        return False
    with workspace_session(engine, identity) as session:
        session.execute(
            text("""
            UPDATE job_discovery_runs
            SET lease_owner=NULL,lease_until=NULL,updated_at=transaction_timestamp()
            WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
              AND status='queued' AND lease_owner=:dispatcher
            """),
            {
                "workspace": identity.workspace_id,
                "owner": identity.actor_id,
                "id": run_id,
                "dispatcher": owner,
            },
        )
    return True


@personal_data_operation()
def claim_discovery_run(
    engine: Engine, identity: WorkspaceContext, run_id: UUID, lease_owner: str
) -> dict | None:
    if not lease_owner or len(lease_owner) > 160:
        raise ValueError("invalid worker lease owner")
    with workspace_session(engine, identity) as session:
        row = (
            session.execute(
                text("""
            UPDATE job_discovery_runs
            SET status='running',lease_owner=:worker,
                lease_until=transaction_timestamp()+make_interval(secs=>:lease),
                attempts=attempts+1,started_at=coalesce(started_at,transaction_timestamp()),
                error_code=NULL,updated_at=transaction_timestamp()
            WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id AND status='queued'
            RETURNING id,platform,query,city,result_limit,attempts,created_at
            """),
                {
                    "worker": lease_owner,
                    "lease": _LEASE_SECONDS,
                    "workspace": identity.workspace_id,
                    "owner": identity.actor_id,
                    "id": run_id,
                },
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        result = dict(row)
        result["refresh_ordinal"] = session.scalar(
            text("""
            SELECT count(*) FROM job_discovery_runs
            WHERE workspace_id=:workspace AND owner_id=:owner AND platform=:platform
              AND query=:query AND city IS NOT DISTINCT FROM :city
              AND result_limit=:limit AND status IN ('succeeded','partial')
              AND (created_at,id)<(:created_at,:id)
            """),
            {
                "workspace": identity.workspace_id,
                "owner": identity.actor_id,
                "platform": row["platform"],
                "query": row["query"],
                "city": row["city"],
                "limit": row["result_limit"],
                "created_at": row["created_at"],
                "id": row["id"],
            },
        )
        return result


@personal_data_operation()
def recent_nowcoder_job_ids(engine: Engine, identity: WorkspaceContext) -> set[int]:
    """Ids already stored recently enough that a repeat scan can reuse them."""

    with workspace_session(engine, identity, read_only=True) as session:
        rows = session.execute(
            text("""
            SELECT platform_job_id FROM job_postings
            WHERE workspace_id=:workspace AND owner_id=:owner AND platform='nowcoder'
              AND fetched_at>transaction_timestamp()-make_interval(hours=>:hours)
              AND (deliver_end IS NULL OR deliver_end>transaction_timestamp())
            """),
            {
                "workspace": identity.workspace_id,
                "owner": identity.actor_id,
                "hours": _RECENT_JOB_HOURS,
            },
        ).scalars()
        return {int(job_id) for job_id in rows}


@personal_data_operation()
def record_discovered_job(
    engine: Engine,
    identity: WorkspaceContext,
    run_id: UUID,
    lease_owner: str,
    record,
) -> bool:
    if record.platform != "nowcoder" or record.fetched_at.tzinfo is None:
        raise JobDiscoveryError("invalid_result")
    with workspace_session(engine, identity) as session:
        active = session.execute(
            text("""
            SELECT id FROM job_discovery_runs
            WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
              AND status='running' AND lease_owner=:worker
              AND lease_until>transaction_timestamp() FOR UPDATE
            """),
            {
                "workspace": identity.workspace_id,
                "owner": identity.actor_id,
                "id": run_id,
                "worker": lease_owner,
            },
        ).first()
        if active is None:
            return False
        _upsert_job_posting(session, identity, record, run_id)
        session.execute(
            text("""
            UPDATE job_discovery_runs
            SET discovered_count=LEAST(result_limit,discovered_count+1),
                updated_at=transaction_timestamp()
            WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
            """),
            {"workspace": identity.workspace_id, "owner": identity.actor_id, "id": run_id},
        )
        return True


@personal_data_operation()
def update_discovery_progress(
    engine: Engine,
    identity: WorkspaceContext,
    run_id: UUID,
    lease_owner: str,
    scanned_count: int,
    skipped_count: int,
) -> bool:
    if (
        type(scanned_count) is not int
        or type(skipped_count) is not int
        or scanned_count < 0
        or skipped_count < 0
        or skipped_count > scanned_count
    ):
        raise JobDiscoveryError("invalid_result")
    with workspace_session(engine, identity) as session:
        row = session.execute(
            text("""
            UPDATE job_discovery_runs
            SET scanned_count=:scanned,skipped_count=:skipped,
                updated_at=transaction_timestamp()
            WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
              AND status='running' AND lease_owner=:worker
              AND lease_until>transaction_timestamp()
            RETURNING id
            """),
            {
                "scanned": scanned_count,
                "skipped": skipped_count,
                "workspace": identity.workspace_id,
                "owner": identity.actor_id,
                "id": run_id,
                "worker": lease_owner,
            },
        ).first()
        return row is not None


@personal_data_operation()
def complete_discovery_run(
    engine: Engine,
    identity: WorkspaceContext,
    run_id: UUID,
    lease_owner: str,
    batch: DiscoveryBatch,
) -> dict:
    if len(batch.records) > 100 or batch.scanned_count < 0 or batch.skipped_count < 0:
        raise JobDiscoveryError("invalid_result")
    status = "partial" if batch.partial else "succeeded"
    with workspace_session(engine, identity) as session:
        active = session.execute(
            text("""
            SELECT id FROM job_discovery_runs
            WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
              AND status='running' AND lease_owner=:worker
              AND lease_until>transaction_timestamp() FOR UPDATE
            """),
            {
                "workspace": identity.workspace_id,
                "owner": identity.actor_id,
                "id": run_id,
                "worker": lease_owner,
            },
        ).first()
        if active is None:
            raise JobDiscoveryError("run_lease_lost")
        for record in batch.records:
            if record.platform != "nowcoder" or record.fetched_at.tzinfo is None:
                raise JobDiscoveryError("invalid_result")
            _upsert_job_posting(session, identity, record, run_id)
        row = (
            session.execute(
                text("""
            UPDATE job_discovery_runs SET status=:status,error_code=NULL,
                scanned_count=:scanned,skipped_count=:skipped,discovered_count=:discovered,
                lease_owner=NULL,lease_until=NULL,finished_at=transaction_timestamp(),
                updated_at=transaction_timestamp()
            WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
            RETURNING id,workspace_id,owner_id,request_id,platform,query,city,result_limit,
                status,error_code,scanned_count,skipped_count,discovered_count,attempts,
                created_at,started_at,finished_at,updated_at
            """),
                {
                    "status": status,
                    "scanned": batch.scanned_count,
                    "skipped": batch.skipped_count,
                    "discovered": len(batch.records),
                    "workspace": identity.workspace_id,
                    "owner": identity.actor_id,
                    "id": run_id,
                },
            )
            .mappings()
            .one()
        )
        return _run_view(row)


@personal_data_operation()
def fail_discovery_run(
    engine: Engine,
    identity: WorkspaceContext,
    run_id: UUID,
    lease_owner: str,
    error_code: str,
) -> dict:
    safe_code = error_code if error_code in _ERROR_CODES else "source_unavailable"
    with workspace_session(engine, identity) as session:
        row = (
            session.execute(
                text("""
            UPDATE job_discovery_runs SET status='failed',error_code=:error,
                lease_owner=NULL,lease_until=NULL,finished_at=transaction_timestamp(),
                updated_at=transaction_timestamp()
            WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
              AND status='running' AND lease_owner=:worker
            RETURNING id,workspace_id,owner_id,request_id,platform,query,city,result_limit,
                status,error_code,scanned_count,skipped_count,discovered_count,attempts,
                created_at,started_at,finished_at,updated_at
            """),
                {
                    "error": safe_code,
                    "workspace": identity.workspace_id,
                    "owner": identity.actor_id,
                    "id": run_id,
                    "worker": lease_owner,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise JobDiscoveryError("run_lease_lost")
        return _run_view(row)


@personal_data_operation()
def get_discovery_run(engine: Engine, identity: WorkspaceContext, run_id: UUID) -> dict | None:
    with workspace_session(engine, identity, read_only=True) as session:
        row = (
            session.execute(
                text("""
            SELECT id,workspace_id,owner_id,request_id,platform,query,city,result_limit,status,
                error_code,scanned_count,skipped_count,discovered_count,attempts,created_at,
                started_at,finished_at,updated_at
            FROM job_discovery_runs
            WHERE workspace_id=:workspace AND owner_id=:owner AND id=:id
            """),
                {"workspace": identity.workspace_id, "owner": identity.actor_id, "id": run_id},
            )
            .mappings()
            .one_or_none()
        )
        return _run_view(row) if row is not None else None


@personal_data_operation()
def get_job_discovery_snapshot(engine: Engine, identity: WorkspaceContext) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        runs = (
            session.execute(
                text("""
            SELECT id,workspace_id,owner_id,request_id,platform,query,city,status,error_code,
                scanned_count,skipped_count,discovered_count,
                created_at,started_at,finished_at,updated_at
            FROM job_discovery_runs
            WHERE workspace_id=:workspace AND owner_id=:owner AND platform='nowcoder'
            ORDER BY created_at DESC,id DESC
            """),
                {"workspace": identity.workspace_id, "owner": identity.actor_id},
            )
            .mappings()
            .all()
        )
        completed_row = next(
            (
                run
                for run in runs
                if run["status"] in {"succeeded", "partial"} and run["discovered_count"] > 0
            ),
            None,
        )
        if completed_row is None:
            completed_row = next(
                (run for run in runs if run["status"] in {"succeeded", "partial"}), None
            )
        streaming_row = next(
            (run for run in runs if run["status"] == "running" and run["discovered_count"] > 0),
            None,
        )
        visible_row = streaming_row or completed_row
        postings = (
            session.execute(
                text("""
            SELECT platform,platform_job_id,title,company,city,salary,requirements,duties,career,
                salary_min,salary_max,salary_months,salary_bucket,experience,education,industry,
                company_size,summary,source_url,fetched_at,deliver_end,status,created_at,updated_at,
                discovery_run_id
            FROM job_postings WHERE workspace_id=:workspace AND owner_id=:owner AND platform='nowcoder'
              AND (deliver_end IS NULL OR deliver_end>transaction_timestamp())
            ORDER BY fetched_at DESC,platform_job_id
            """),
                {"workspace": identity.workspace_id, "owner": identity.actor_id},
            )
            .mappings()
            .all()
        )
        if visible_row is not None:
            run_postings = [
                posting
                for posting in postings
                if posting["discovery_run_id"] == visible_row["id"]
            ]
            has_run_batches = session.scalar(
                text("""
                SELECT EXISTS (
                    SELECT 1 FROM job_postings
                    WHERE workspace_id=:workspace AND owner_id=:owner
                      AND discovery_run_id IS NOT NULL
                )
                """),
                {"workspace": identity.workspace_id, "owner": identity.actor_id},
            )
            if run_postings or has_run_batches:
                postings = run_postings
        postings = [
            {key: value for key, value in posting.items() if key != "discovery_run_id"}
            for posting in postings
        ]
        dismissed = set(
            session.execute(
                text("""
                SELECT job_dismissed FROM user_preferences
                WHERE workspace_id=:workspace AND owner_id=:owner
                """),
                {"workspace": identity.workspace_id, "owner": identity.actor_id},
            ).scalar_one_or_none()
            or []
        )
        saved_job_ids = set(
            session.execute(
                text("""
                SELECT provider_job_id FROM (
                    SELECT DISTINCT ON (role_id)
                        provider_job_id,discovery_provider,archived
                    FROM role_versions
                    WHERE workspace_id=:workspace AND owner_id=:owner
                    ORDER BY role_id,revision DESC
                ) latest
                WHERE NOT archived AND discovery_provider='nowcoder'
                  AND provider_job_id IS NOT NULL
                """),
                {"workspace": identity.workspace_id, "owner": identity.actor_id},
            ).scalars()
        )
        if visible_row is not None:
            wanted_experience = requested_experience(visible_row["query"])
            postings = [
                posting
                for posting in postings
                if matches_job_search(
                    posting["title"],
                    posting["career"],
                    posting["city"],
                    visible_row["query"],
                    visible_row["city"],
                )
                and (
                    wanted_experience is None
                    or posting["experience"] is None
                    or posting["experience"] == wanted_experience
                )
            ][:100]
        else:
            postings = []
        postings = [
            posting
            for posting in postings
            if f"{posting['platform']}:{posting['platform_job_id']}" not in dismissed
            and str(posting["platform_job_id"]) not in saved_job_ids
        ]
    newest = _run_view(runs[0]) if runs else None
    last_success_run = _run_view(completed_row) if completed_row is not None else None
    # Keep the timestamp on the same run that produced the visible records;
    # otherwise a later empty result would claim a success for other postings.
    last_success = completed_row["finished_at"] if completed_row is not None else None
    latest_completed = next(
        (
            run
            for run in runs
            if run["status"] in {"succeeded", "failed", "partial"}
            and run["error_code"] != "superseded"
        ),
        None,
    )
    if latest_completed is None:
        status = "user_action_required"
    elif latest_completed["status"] in {"succeeded", "partial"}:
        status = "available"
    else:
        status = "temporarily_unavailable"
    reasons = (
        recommendation_reasons(
            get_profile(engine, identity), (record["requirements"] for record in postings)
        )
        if postings
        else ()
    )
    nowcoder = {
        "platform": "nowcoder",
        "status": status,
        "error_code": newest["error_code"] if newest else None,
        "last_success_at": last_success.isoformat() if last_success else None,
        "last_success_run": last_success_run,
        "latest_run": newest,
        "records": [
            {
                **dict(record),
                "recommendation_reason": reason,
                "fetched_at": record["fetched_at"].isoformat(),
                "deliver_end": (
                    record["deliver_end"].isoformat() if record["deliver_end"] else None
                ),
                "created_at": record["created_at"].isoformat(),
                "updated_at": record["updated_at"].isoformat(),
            }
            for record, reason in zip(postings, reasons, strict=True)
        ],
    }
    return {
        "schema_version": "job-discovery-snapshot-v1",
        "comparison_available": True,
        "platforms": [nowcoder],
    }
