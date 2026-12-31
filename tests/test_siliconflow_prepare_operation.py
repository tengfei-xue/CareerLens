"""The prepared operation must keep the SiliconFlow identity from its budget."""

import hashlib
from uuid import uuid4

import pytest
from cr_core.preparation_model_policy import PreparationModelPolicy
from cr_core.research.ledger_coordinator import prepare_operation
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_plans import create_model_plan, decide_model_plan
from cr_core.research.model_providers import active_route
from cr_core.research.model_v2 import evidence_items, seal_evidence
from cr_core.research.model_v2_runtime import _references_for_seal
from cr_core.research.planning import PreparationBinding, ProfileInput
from cr_core.research.tasks import claim_run
from cr_core.research.user_interaction import get_task_interaction, save_task_answers
from cr_core.research.user_questions import UserAnswer
from cr_core.sources.markdown import MarkdownLocator
from cr_core.sources.retrieval import EvidenceReference
from cr_core.tenancy import workspace_session
from sqlalchemy import text
from test_database import db as db
from test_model_plan_consent import add_account, quota
from test_preparation_execution import convert, preparation, source
from test_preparation_model_policy import active_config
from test_source_publication import artifact as artifact
from test_task_user_interaction import request

pytestmark = pytest.mark.integration

OWNER = "siliconflow-prepare-worker"
ACTIVE = active_route(None)


def confirmed_run(db, artifact):
    _, original = preparation(db, identity=db.a.context)
    publication, _, _ = source(
        db, db.a.context, artifact, path="siliconflow-" + uuid4().hex + ".md"
    )
    with workspace_session(db.app, db.a.context) as session:
        rows = session.execute(
            text("""
            SELECT id,text,locator_json FROM chunks
            WHERE workspace_id=:workspace AND source_version_id=:version
            ORDER BY ordinal
            """),
            {"workspace": db.a.w, "version": publication.source_version_id},
        ).mappings()
    refs = tuple(
        EvidenceReference(
            source_id=publication.source_id,
            source_version_id=publication.source_version_id,
            chunk_id=row["id"],
            text=row["text"],
            locator=MarkdownLocator.model_validate(row["locator_json"]),
        )
        for row in rows
    )
    reviewed = convert(db, db.a.context, original)["snapshot"]
    account_id = add_account(db, provider=ACTIVE.provider, model=ACTIVE.model)
    config = active_config()
    task_id = uuid4()
    draft = create_model_plan(
        db.app,
        db.a.context,
        task_id,
        ProfileInput.model_validate(reviewed["request"]),
        account_id,
        config,
        quota(),
        preparation=PreparationBinding.model_validate(reviewed["preparation"]),
    )
    policy = PreparationModelPolicy(
        account_id=account_id,
        config=config,
        quota=quota(),
    )
    view = get_task_interaction(db.app, db.a.context, task_id)
    assert view["available"]
    first = save_task_answers(
        db.app,
        db.a.context,
        task_id,
        request(view, final=True),
        submit=True,
        model_policy=policy,
    )
    assert first["continuation"] == "answer_questions"
    follow_up = get_task_interaction(db.app, db.a.context, task_id)
    last = save_task_answers(
        db.app,
        db.a.context,
        task_id,
        request(
            follow_up,
            final=True,
            answers=[
                UserAnswer(question_id=q["id"], status="unsure")
                for q in follow_up["interaction"]["questions"]
            ],
        ),
        submit=True,
        model_policy=policy,
    )
    assert last["continuation"] == "review_plan"
    decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        last["plan_revision"],
        last["plan_digest"],
        "confirmed",
        config,
    )
    lease = claim_run(db.app, db.a.context, draft["run_id"], OWNER)
    with workspace_session(db.app, db.a.context) as session:
        goal = session.scalar(
            text("SELECT goal FROM research_tasks WHERE workspace_id=:workspace AND id=:task"),
            {"workspace": db.a.w, "task": task_id},
        )
    return lease, last, config.model_dump(mode="json"), goal, account_id, refs


def test_prepared_operation_uses_siliconflow_budget_identity(db, artifact):
    lease, plan, config, goal, account_id, refs = confirmed_run(db, artifact)
    seal_id = seal_evidence(db.app, db.a.context, lease, refs)
    refs = _references_for_seal(db.app, db.a.context, seal_id)
    _, items = evidence_items(db.app, db.a.context, refs)
    payload = b'{"synthetic":"siliconflow"}'
    binding = {
        "version": "model-binding-v1",
        "workspace_id": str(db.a.w),
        "task_id": str(lease.task_id),
        "run_id": str(lease.run_id),
        "account_id": str(account_id),
        "goal_sha256": hashlib.sha256(goal.encode()).hexdigest(),
        "plan_revision": plan["plan_revision"],
        "plan_digest": plan["plan_digest"],
        "config_sha256": canonical_sha256(config),
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
        "evidence_sha256": canonical_sha256(items),
        "provider": ACTIVE.provider,
        "model": ACTIVE.model,
        "endpoint": ACTIVE.endpoint_id,
        "graph_version": "research-model-v2",
    }
    prepared = prepare_operation(
        db.app,
        db.a.context,
        lease.run_id,
        config=config,
        binding=binding,
        payload=payload,
        evidence=tuple(items),
    )
    assert prepared.operation_id
    with db.owner.connect() as conn:
        row = (
            conn.execute(
                text("""
                SELECT provider,model,adapter_version,status
                FROM tool_operations
                WHERE workspace_id=:workspace AND id=:operation
                """),
                {"workspace": db.a.w, "operation": prepared.operation_id},
            )
            .mappings()
            .one()
        )
    assert dict(row) == {
        "provider": ACTIVE.provider,
        "model": ACTIVE.model,
        "adapter_version": "deepseek-strict-preparation-report-v5",
        "status": "PREPARED",
    }


def test_migration_keeps_siliconflow_identity_and_v5_seal(db):
    with db.owner.connect() as conn:
        definition = conn.scalar(
            text(
                "SELECT pg_get_functiondef("
                "'public.cr_model_prepare_operation(uuid,jsonb,jsonb,text,integer,jsonb)'"
                "::regprocedure)"
            )
        )
    assert "config_value->>'provider',config_value->>'model'" in definition
    assert "deepseek-strict-preparation-report-v4" in definition
    assert "deepseek-strict-preparation-report-v5" in definition
