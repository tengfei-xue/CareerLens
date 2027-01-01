"""Internal profile-plan-v2 draft and restricted consent operations.

Creation and confirmation use trusted server configuration and explicit consent.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Never
from uuid import UUID, uuid4

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from cr_core.model_provider_store import active_provider_route
from cr_core.research.byok import byok_route_matches, reviewed_destination, route_digest
from cr_core.research.errors import ResearchTaskError
from cr_core.research.events import append_task_event
from cr_core.research.model_planning import (
    ConsentConfig,
    ModelPlanRevision,
    ModelPlanSnapshot,
    ModelQuota,
    PreparationAnswerBatch,
    PreparationAnswerRound,
    assemble_consent,
    model_plan_digest,
)
from cr_core.research.planning import PlanContent, PreparationBinding, ProfileInput, generate_plan
from cr_core.tenancy import WorkspaceContext, workspace_session


class ModelPlanError(ResearchTaskError):
    """Stable internal error without provider, payload or credential details."""


def _fail(code: str) -> Never:
    raise ModelPlanError(code)


# The plan-confirmation guard raises 23514 both for "background answers are
# still pending" and for genuine consent-snapshot failures. Only the first is
# a distinct, recoverable state the caller can act on, so it gets its own code.
_PENDING_ANSWERS_MESSAGE = "complete background questions before consent"


def _check_violation_message(exc: DBAPIError) -> str:
    orig = getattr(exc, "orig", None)
    primary = getattr(getattr(orig, "diag", None), "message_primary", None)
    if primary:
        return str(primary)
    return str(orig) if orig is not None else ""


def _uuid(value: object) -> UUID:
    if not isinstance(value, UUID):
        _fail("model_plan_invalid")
    return value


def _revision(value: object) -> int:
    if type(value) is not int or not 1 <= value <= 20:
        _fail("model_plan_invalid")
    return value


def _require_ready(session) -> None:
    try:
        ready = session.scalar(text("SELECT public.cr_model_consent_ready()"))
    except DBAPIError:
        _fail("database_not_ready")
    if ready is not True:
        _fail("database_not_ready")


def _account(session, identity: WorkspaceContext, account_id: UUID) -> Mapping[str, object]:
    row = (
        session.execute(
            text("""
            SELECT id,owner_actor_id,authorized_by,authorization_version,
                authorization_evidence_sha256,provider,model,currency,pricing_version,
                pricing_json,pricing_sha256,enabled,blocked,breached,valid_from,expires_at,
                authorized_at,request_limit,input_token_limit,output_token_limit,cost_limit_micro
            FROM model_budget_accounts
            WHERE workspace_id=:workspace AND id=:account AND owner_actor_id=:actor
            """),
            {
                "workspace": identity.workspace_id,
                "account": account_id,
                "actor": identity.actor_id,
            },
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        _fail("model_authorization_not_found")
    return dict(row)


def _snapshot(
    request: ProfileInput,
    content: PlanContent,
    revision: int,
    account: Mapping[str, object],
    config: ConsentConfig,
    quota: ModelQuota,
    preparation: PreparationBinding | None = None,
    answer_round: PreparationAnswerRound | None = None,
    answer_batches: list[PreparationAnswerBatch] | None = None,
) -> ModelPlanSnapshot:
    try:
        consent = assemble_consent(account, config, quota)
        return ModelPlanSnapshot(
            schema_version="profile-plan-v2",
            request=ProfileInput.model_validate(request.model_dump()),
            preparation=preparation,
            answer_round=answer_round,
            answer_batches=answer_batches,
            plan=ModelPlanRevision(
                revision=revision,
                status="pending_confirmation",
                content=PlanContent.model_validate(content.model_dump()),
                model_consent=consent,
            ),
        )
    except ValueError:
        _fail("model_plan_invalid")


def refresh_model_consent(
    session,
    identity: WorkspaceContext,
    snapshot: ModelPlanSnapshot,
    account_id: UUID,
    config: ConsentConfig,
    quota: ModelQuota,
) -> ModelPlanSnapshot:
    """Re-bind an in-place revised snapshot to the currently authorized account.

    Revisions that mutate a pending plan must not carry forward the consent of an
    account that may since have been blocked, rotated or expired.
    """
    account = _account(session, identity, _uuid(account_id))
    try:
        config = ConsentConfig.model_validate(config.model_dump())
        quota = ModelQuota.model_validate(quota.model_dump())
        consent = assemble_consent(account, config, quota)
        return snapshot.model_copy(
            update={
                "plan": snapshot.plan.model_copy(update={"model_consent": consent}),
            }
        )
    except ValueError:
        _fail("model_plan_invalid")


def _row(session, identity: WorkspaceContext, task_id: UUID, *, lock: bool = False):
    suffix = " FOR UPDATE OF t,r" if lock else ""
    row = (
        session.execute(
            text(
                """
                SELECT t.owner_id,t.status task_status,t.current_run_id,r.id run_id,
                    r.generation,r.status run_status,r.input_snapshot
                FROM research_tasks t JOIN research_runs r
                  ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                WHERE t.workspace_id=:workspace AND t.id=:task
                """
                + suffix
            ),
            {"workspace": identity.workspace_id, "task": task_id},
        )
        .mappings()
        .one_or_none()
    )
    if (
        row is None
        or row["owner_id"] != identity.actor_id
        or row["input_snapshot"].get("schema_version") != "profile-plan-v2"
    ):
        _fail("plan_not_found")
    return row


def _view(row, snapshot: ModelPlanSnapshot) -> dict:
    digest = model_plan_digest(snapshot)
    return {
        "task_id": str(row["task_id"]),
        "run_id": str(row["run_id"]),
        "generation": row["generation"],
        "task_status": row["task_status"],
        "run_status": row["run_status"],
        "revision": snapshot.plan.revision,
        "plan_status": snapshot.plan.status,
        "snapshot": snapshot.model_dump(mode="json"),
        "digest": digest,
    }


def _source_coverage(session, identity, snapshot: ModelPlanSnapshot) -> dict | None:
    """Report which requirements the bound source versions actually support.

    This runs the same lexical gate that publication applies, before the user
    confirms. A plan made only from unrelated material can then say so up front
    instead of producing a zero-citation report afterward.
    """

    binding = snapshot.preparation
    if binding is None:
        return None
    from cr_core.research.model_preparation import text_supports_requirement
    from cr_core.research.preparation_context import load_preparation_context

    try:
        context = load_preparation_context(session, identity, snapshot)
        texts = (
            session.execute(
                text(
                    """
                    SELECT text FROM chunks
                    WHERE workspace_id=:workspace
                      AND source_version_id = ANY(CAST(:versions AS uuid[]))
                      AND char_length(text)<=16000
                    LIMIT 1000
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "versions": [str(item) for item in binding.source_version_ids],
                },
            )
            .scalars()
            .all()
        )
    except ResearchTaskError:
        return None
    uncovered = [
        focus.line
        for focus in context.focus
        if not any(text_supports_requirement(value, focus.role_requirement) for value in texts)
    ]
    return {
        "total": len(context.focus),
        "covered": len(context.focus) - len(uncovered),
        "uncovered_lines": uncovered,
    }


def _view_with_coverage(session, identity, row, snapshot: ModelPlanSnapshot) -> dict:
    view = _view(row, snapshot)
    if snapshot.plan.model_consent.processing.provider == "custom":
        view["byok_target"] = reviewed_destination(
            session, identity, row["task_id"], view["digest"]
        )
    view["source_coverage"] = _source_coverage(session, identity, snapshot)
    return view


def record_pending_plan(
    session, identity: WorkspaceContext, task_id: UUID, run_id: UUID, snapshot: ModelPlanSnapshot
) -> str:
    digest = model_plan_digest(snapshot)
    append_task_event(
        session,
        identity,
        task_id,
        run_id,
        "plan_pending_confirmation",
        {
            "task_id": str(task_id),
            "run_id": str(run_id),
            "plan_revision": snapshot.plan.revision,
            "plan_digest": digest,
            "status": "pending_confirmation",
        },
    )
    if snapshot.plan.model_consent.processing.provider == "custom":
        route = active_provider_route(session, identity)
        if route is None:
            _fail("preparation_model_unavailable")
        append_task_event(
            session,
            identity,
            task_id,
            run_id,
            "byok_route_bound",
            {
                "plan_digest": digest,
                "route_digest": route_digest(route),
            },
        )
    return digest


def _create_model_plan_in_session(
    session,
    identity,
    task_id,
    request,
    account_id,
    config,
    quota,
    *,
    preparation=None,
) -> dict:
    """Create inside caller transaction without consent or execution side effects."""
    run_id = uuid4()
    _require_ready(session)
    existing = (
        session.execute(
            text("""
            SELECT t.owner_id,t.status task_status,r.id run_id,r.generation,
                r.status run_status,r.input_snapshot
            FROM research_tasks t LEFT JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            WHERE t.workspace_id=:workspace AND t.id=:task
            """),
            {"workspace": identity.workspace_id, "task": task_id},
        )
        .mappings()
        .one_or_none()
    )
    if existing is not None:
        if (
            existing["owner_id"] != identity.actor_id
            or existing["run_id"] is None
            or existing["input_snapshot"].get("schema_version") != "profile-plan-v2"
            or existing["input_snapshot"].get("request") != request.model_dump(mode="json")
        ):
            _fail("task_id_conflict")
        snapshot = ModelPlanSnapshot.model_validate(existing["input_snapshot"])
        if snapshot.preparation != preparation:
            _fail("task_id_conflict")
        return _view_with_coverage(session, identity, {**existing, "task_id": task_id}, snapshot)
    account = _account(session, identity, account_id)
    content = generate_plan(request)
    snapshot = _snapshot(request, content, 1, account, config, quota, preparation)
    session.execute(
        text("""
        INSERT INTO research_tasks(workspace_id,id,owner_id,goal,status)
        VALUES (:workspace,:task,:actor,:goal,'waiting_user')
        """),
        {
            "workspace": identity.workspace_id,
            "task": task_id,
            "actor": identity.actor_id,
            "goal": request.goal,
        },
    )
    session.execute(
        text("""
        INSERT INTO research_runs(workspace_id,id,task_id,generation,status,
            graph_version,input_snapshot,budget)
        VALUES (:workspace,:run,:task,1,'waiting_user','research-v1',
            CAST(:snapshot AS jsonb),CAST(:budget AS jsonb))
        """),
        {
            "workspace": identity.workspace_id,
            "run": run_id,
            "task": task_id,
            "snapshot": snapshot.model_dump_json(),
            "budget": snapshot.plan.content.budget.model_dump_json(),
        },
    )
    session.execute(
        text("""
        UPDATE research_tasks SET current_run_id=:run,updated_at=now()
        WHERE workspace_id=:workspace AND id=:task
        """),
        {"workspace": identity.workspace_id, "task": task_id, "run": run_id},
    )
    record_pending_plan(session, identity, task_id, run_id, snapshot)
    from cr_core.research.user_interaction import seed_model_preparation_questions

    seed_model_preparation_questions(session, identity, task_id, run_id, snapshot)
    return _view_with_coverage(
        session,
        identity,
        {
            "task_id": task_id,
            "run_id": run_id,
            "generation": 1,
            "task_status": "waiting_user",
            "run_status": "waiting_user",
        },
        snapshot,
    )


def create_model_plan(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    request: ProfileInput,
    account_id: UUID,
    config: ConsentConfig,
    quota: ModelQuota,
    *,
    preparation: PreparationBinding | None = None,
) -> dict:
    """Create a waiting_user v2 draft; this creates no consent, budget or outbox."""
    task_id = _uuid(task_id)
    account_id = _uuid(account_id)
    try:
        request = ProfileInput.model_validate(request.model_dump())
        config = ConsentConfig.model_validate(config.model_dump())
        quota = ModelQuota.model_validate(quota.model_dump())
        if preparation is not None:
            preparation = PreparationBinding.model_validate(preparation.model_dump())
    except ValueError:
        _fail("model_plan_invalid")
    try:
        with workspace_session(engine, identity) as session:
            return _create_model_plan_in_session(
                session,
                identity,
                task_id,
                request,
                account_id,
                config,
                quota,
                preparation=preparation,
            )
    except IntegrityError as exc:
        sqlstate = getattr(exc.orig, "sqlstate", None)
        if sqlstate != "23505":
            if sqlstate == "23514":
                _fail("model_plan_invalid")
            if sqlstate == "42501":
                _fail("plan_authorization_denied")
            raise
        with workspace_session(engine, identity) as session:
            row = _row(session, identity, task_id)
            snapshot = ModelPlanSnapshot.model_validate(row["input_snapshot"])
            if snapshot.request != request or snapshot.preparation != preparation:
                _fail("task_id_conflict")
            return _view_with_coverage(session, identity, {**row, "task_id": task_id}, snapshot)


def get_model_plan(engine: Engine, identity: WorkspaceContext, task_id: UUID) -> dict:
    task_id = _uuid(task_id)
    with workspace_session(engine, identity) as session:
        row = _row(session, identity, task_id)
        snapshot = ModelPlanSnapshot.model_validate(row["input_snapshot"])
        history = (
            session.execute(
                text("""
                SELECT seq,event_type,payload,created_at
                FROM research_task_events
                WHERE workspace_id=:workspace AND task_id=:task
                  AND event_type LIKE 'plan_%'
                ORDER BY seq
                """),
                {"workspace": identity.workspace_id, "task": task_id},
            )
            .mappings()
            .all()
        )
        result = _view_with_coverage(session, identity, {**row, "task_id": task_id}, snapshot)
        result["history"] = [dict(item) for item in history]
        return result


def revise_model_plan(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    revision: int,
    content: PlanContent,
    account_id: UUID,
    config: ConsentConfig,
    quota: ModelQuota,
) -> dict:
    task_id = _uuid(task_id)
    account_id = _uuid(account_id)
    revision = _revision(revision)
    try:
        content = PlanContent.model_validate(content.model_dump())
        config = ConsentConfig.model_validate(config.model_dump())
        quota = ModelQuota.model_validate(quota.model_dump())
    except ValueError:
        _fail("model_plan_invalid")
    with workspace_session(engine, identity) as session:
        _require_ready(session)
        row = _row(session, identity, task_id, lock=True)
        current = ModelPlanSnapshot.model_validate(row["input_snapshot"])
        if current.plan.status != "pending_confirmation" or row["task_status"] != "waiting_user":
            _fail("plan_not_editable")
        if current.plan.revision != revision:
            _fail("plan_version_conflict")
        account = _account(session, identity, account_id)
        candidate = _snapshot(
            current.request,
            content,
            revision,
            account,
            config,
            quota,
            current.preparation,
            current.answer_round,
            current.answer_batches,
        )
        if (
            current.plan.content == content
            and current.plan.model_consent == candidate.plan.model_consent
            and (
                config.provider != "custom"
                or byok_route_matches(
                    session,
                    identity,
                    task_id,
                    model_plan_digest(current),
                    active_provider_route(session, identity),
                )
            )
        ):
            return _view_with_coverage(session, identity, {**row, "task_id": task_id}, current)
        if revision >= 20:
            _fail("plan_revision_limit")
        revised = _snapshot(
            current.request,
            content,
            revision + 1,
            account,
            config,
            quota,
            current.preparation,
            current.answer_round,
            current.answer_batches,
        )
        session.execute(
            text("""
            UPDATE research_runs SET input_snapshot=CAST(:snapshot AS jsonb),
                budget=CAST(:budget AS jsonb),status='waiting_user'
            WHERE workspace_id=:workspace AND id=:run
            """),
            {
                "snapshot": revised.model_dump_json(),
                "budget": revised.plan.content.budget.model_dump_json(),
                "workspace": identity.workspace_id,
                "run": row["run_id"],
            },
        )
        session.execute(
            text("""
            UPDATE research_tasks SET status='waiting_user',version=version+1,updated_at=now()
            WHERE workspace_id=:workspace AND id=:task
            """),
            {"workspace": identity.workspace_id, "task": task_id},
        )
        record_pending_plan(session, identity, task_id, row["run_id"], revised)
        return _view_with_coverage(
            session,
            identity,
            {
                **row,
                "task_id": task_id,
                "task_status": "waiting_user",
                "run_status": "waiting_user",
            },
            revised,
        )


def decide_model_plan(
    engine: Engine,
    identity: WorkspaceContext,
    task_id: UUID,
    revision: int,
    digest: str,
    decision: str,
    config: ConsentConfig | None,
) -> dict:
    task_id = _uuid(task_id)
    revision = _revision(revision)
    if decision not in {"confirmed", "rejected"}:
        _fail("invalid_plan_decision")
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        _fail("model_plan_invalid")
    config_value = None
    if decision == "confirmed":
        if config is None:
            _fail("model_plan_invalid")
        try:
            config = ConsentConfig.model_validate(config.model_dump())
            config_value = json.dumps(config.model_dump(mode="json"), ensure_ascii=False)
        except ValueError:
            _fail("model_plan_invalid")
    try:
        with workspace_session(engine, identity) as session:
            _require_ready(session)
            if decision == "confirmed" and config.provider == "custom":
                current = _row(session, identity, task_id)["input_snapshot"]
                if current["plan"]["status"] == "pending_confirmation" and not byok_route_matches(
                    session, identity, task_id, digest, active_provider_route(session, identity)
                ):
                    _fail("model_consent_invalid")
            session.execute(
                text("""
                SELECT cr_model_confirm_plan(
                    :task,:revision,:digest,:decision,CAST(:config AS jsonb))
                """),
                {
                    "task": task_id,
                    "revision": revision,
                    "digest": digest,
                    "decision": decision,
                    "config": config_value,
                },
            ).scalar_one()
    except DBAPIError as exc:
        sqlstate = getattr(exc.orig, "sqlstate", None)
        if sqlstate == "P0409":
            _fail("plan_decision_conflict")
        if sqlstate == "P0404":
            _fail("plan_not_found")
        if sqlstate == "42501":
            _fail("plan_authorization_denied")
        if sqlstate == "54000":
            _fail("model_quota_exceeded")
        if sqlstate == "55000":
            _fail("database_not_ready")
        if sqlstate == "23514":
            if _PENDING_ANSWERS_MESSAGE in _check_violation_message(exc):
                _fail("interaction_answers_required")
            _fail("model_consent_invalid")
        raise
    return get_model_plan(engine, identity, task_id)
