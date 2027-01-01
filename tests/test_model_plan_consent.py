"""Internal profile-plan-v2 consent against an isolated PostgreSQL/cr_app."""

import copy
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from cr_core.config import Settings
from cr_core.database import BASELINE_REVISION
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_planning import (
    ModelPlanRevision,
    ModelPlanSnapshot,
    ModelQuota,
    assemble_consent,
    authorization_digest,
    model_plan_digest,
)
from cr_core.research.model_plans import (
    create_model_plan,
    decide_model_plan,
    get_model_plan,
    revise_model_plan,
)
from cr_core.research.planning import PlanContent, ProfileInput, generate_plan
from cr_core.research.tasks import (
    ResearchTaskError,
    claim_run,
    mark_run_finished,
    request_cancel,
    request_pause,
    resume_task,
)
from cr_core.research.workflow import execute_claimed_run
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_database import migration
from test_model_planning import synthetic_config
from test_research_planning import profile_input

pytestmark = pytest.mark.integration

PRICE = {
    "input_ceiling": 1000,
    "output_ceiling": 8192,
    "input_rate_micro": 2_000_000,
    "output_rate_micro": 4_000_000,
    "fixed_micro": 0,
    "rounding": "ceil_total_v1",
    "bounds_evidence_sha256": "d" * 64,
}
DELETE = object()


def quota(cost=2400):
    return ModelQuota(
        request_limit=1,
        input_token_limit=1000,
        output_token_limit=100,
        cost_limit_micro=cost,
    )


def add_account(db, **changes):
    now = datetime.now(UTC)
    values = dict(
        workspace_id=db.a.w,
        id=uuid4(),
        authorization_version=uuid4().hex,
        owner_actor_id=db.a.u,
        authorized_by=db.a.u,
        authorization_evidence_sha256="e" * 64,
        provider="deepseek",
        model="deepseek-flash",
        currency="CNY",
        pricing_version=uuid4().hex,
        pricing_json=PRICE,
        pricing_sha256=canonical_sha256(PRICE),
        enabled=True,
        blocked=False,
        breached=False,
        valid_from=now - timedelta(days=1),
        expires_at=now + timedelta(days=1),
        authorized_at=now,
        request_limit=1,
        input_token_limit=1000,
        output_token_limit=8192,
        cost_limit_micro=10000,
    )
    values.update(changes)
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO model_budget_accounts(
                workspace_id,id,authorization_version,owner_actor_id,authorized_by,
                authorization_evidence_sha256,provider,model,currency,pricing_version,
                pricing_json,pricing_sha256,enabled,blocked,breached,valid_from,expires_at,
                authorized_at,request_limit,input_token_limit,output_token_limit,
                cost_limit_micro)
            VALUES (:workspace_id,:id,:authorization_version,:owner_actor_id,:authorized_by,
                :authorization_evidence_sha256,:provider,:model,:currency,:pricing_version,
                CAST(:pricing_json AS jsonb),:pricing_sha256,:enabled,:blocked,:breached,
                :valid_from,:expires_at,:authorized_at,:request_limit,:input_token_limit,
                :output_token_limit,:cost_limit_micro)
            """),
            {
                **values,
                "pricing_json": json.dumps(values["pricing_json"], separators=(",", ":")),
            },
        )
    return values["id"]


def create(db, *, account_id=None, account_changes=None):
    account_id = account_id or add_account(db, **(account_changes or {}))
    task_id = uuid4()
    request = ProfileInput.model_validate(profile_input())
    draft = create_model_plan(
        db.app,
        db.a.context,
        task_id,
        request,
        account_id,
        synthetic_config(),
        quota(),
    )
    return task_id, account_id, request, draft


@pytest.fixture(scope="module")
def validation_account(db):
    return add_account(db)


def snapshot_document(db, account_id, *, request=None):
    with db.owner.connect() as conn:
        account = dict(
            conn.execute(
                text("""
                SELECT id,owner_actor_id,authorized_by,authorization_version,
                    authorization_evidence_sha256,provider,model,currency,pricing_version,
                    pricing_json,pricing_sha256,valid_from,expires_at,authorized_at,
                    request_limit,input_token_limit,output_token_limit,cost_limit_micro
                FROM model_budget_accounts WHERE id=:id
                """),
                {"id": account_id},
            )
            .mappings()
            .one()
        )
    request = request or ProfileInput.model_validate(profile_input())
    consent = assemble_consent(account, synthetic_config(), quota())
    return ModelPlanSnapshot(
        schema_version="profile-plan-v2",
        request=request,
        plan=ModelPlanRevision(
            revision=1,
            status="pending_confirmation",
            content=generate_plan(request),
            model_consent=consent,
        ),
    ).model_dump(mode="json")


def model_counts(db, task_id):
    with db.owner.connect() as conn:
        return tuple(
            conn.scalar(text(sql), {"task": task_id})
            for sql in (
                "SELECT count(*) FROM model_run_consents WHERE task_id=:task",
                "SELECT count(*) FROM model_run_budgets WHERE task_id=:task",
                "SELECT count(*) FROM research_outbox_events WHERE task_id=:task",
                "SELECT count(*) FROM tool_operations WHERE task_id=:task",
                "SELECT count(*) FROM tool_attempts a JOIN tool_operations o "
                "ON o.workspace_id=a.workspace_id AND o.id=a.operation_id "
                "WHERE o.task_id=:task",
                "SELECT count(*) FROM usage_ledger u JOIN tool_operations o "
                "ON o.workspace_id=u.workspace_id AND o.id=u.operation_id "
                "WHERE o.task_id=:task",
            )
        )


def mutate(document, path, value):
    current = document
    for part in path[:-1]:
        current = current[part]
    if value is DELETE:
        del current[path[-1]]
    else:
        current[path[-1]] = value


def test_pending_v2_has_no_consent_budget_outbox_or_execution(db):
    task_id, account_id, request, draft = create(db)
    assert draft["plan_status"] == "pending_confirmation"
    assert draft["task_status"] == draft["run_status"] == "waiting_user"
    assert (
        create_model_plan(
            db.app,
            db.a.context,
            task_id,
            request,
            account_id,
            synthetic_config(),
            quota(),
        )
        == draft
    )
    # A pending plan is rejected by its own status before any execution setup.
    with pytest.raises(ResearchTaskError, match="plan_not_confirmed"):
        claim_run(db.app, db.a.context, UUID(draft["run_id"]), "synthetic")
    assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)
    with db.owner.connect() as conn:
        assert tuple(
            conn.execute(
                text("""
                SELECT t.status,r.status,t.model_ledger_required,r.model_ledger_required,
                    r.graph_version
                FROM research_tasks t JOIN research_runs r
                  ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                WHERE t.id=:task
                """),
                {"task": task_id},
            ).one()
        ) == ("waiting_user", "waiting_user", False, False, "research-v1")


def test_read_revise_and_confirm_bind_complete_v2_snapshot(db):
    task_id, account_id, _, draft = create(db)
    current = get_model_plan(db.app, db.a.context, task_id)
    assert current["digest"] == draft["digest"]
    content = PlanContent.model_validate(current["snapshot"]["plan"]["content"])
    content.research_questions = ['岗位😀\\"的合成问题？']
    revised = revise_model_plan(
        db.app,
        db.a.context,
        task_id,
        1,
        content,
        account_id,
        synthetic_config(),
        quota(),
    )
    assert revised["revision"] == 2 and revised["digest"] != draft["digest"]
    assert (
        revise_model_plan(
            db.app,
            db.a.context,
            task_id,
            2,
            content,
            account_id,
            synthetic_config(),
            quota(),
        )
        == revised
    )
    confirmed = decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        2,
        revised["digest"],
        "confirmed",
        synthetic_config(),
    )
    assert confirmed["plan_status"] == "confirmed"
    assert confirmed["task_status"] == confirmed["run_status"] == "queued"
    assert model_counts(db, task_id) == (1, 1, 1, 0, 0, 0)
    with db.owner.connect() as conn:
        row = conn.execute(
            text("""
            SELECT t.model_ledger_required,r.model_ledger_required,r.graph_version,
                b.requests_committed,b.input_tokens_committed,b.output_tokens_committed,
                b.held_cost_micro,b.settled_cost_micro,b.blocked,b.breached
            FROM research_tasks t JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            JOIN model_run_budgets b
              ON b.workspace_id=r.workspace_id AND b.run_id=r.id
            WHERE t.id=:task
            """),
            {"task": task_id},
        ).one()
        assert tuple(row) == (
            True,
            True,
            "research-model-v2",
            0,
            0,
            0,
            0,
            0,
            False,
            False,
        )
    assert (
        decide_model_plan(
            db.app,
            db.a.context,
            task_id,
            2,
            revised["digest"],
            "confirmed",
            synthetic_config(),
        )
        == confirmed
    )
    assert model_counts(db, task_id) == (1, 1, 1, 0, 0, 0)
    with pytest.raises(ResearchTaskError, match="plan_not_editable"):
        revise_model_plan(
            db.app,
            db.a.context,
            task_id,
            2,
            content,
            account_id,
            synthetic_config(),
            quota(),
        )


def test_reject_is_atomic_and_allocates_nothing(db):
    task_id, _, _, draft = create(db)
    rejected = decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "rejected",
        None,
    )
    assert rejected["plan_status"] == "rejected"
    assert rejected["task_status"] == rejected["run_status"] == "cancelled"
    assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)
    assert (
        decide_model_plan(
            db.app,
            db.a.context,
            task_id,
            draft["revision"],
            draft["digest"],
            "rejected",
            None,
        )
        == rejected
    )
    with pytest.raises(ResearchTaskError, match="plan_decision_conflict"):
        decide_model_plan(
            db.app,
            db.a.context,
            task_id,
            draft["revision"],
            draft["digest"],
            "confirmed",
            synthetic_config(),
        )


@pytest.mark.parametrize(
    ("revision", "digest"),
    [
        (True, "a" * 64),
        (0, "a" * 64),
        (21, "a" * 64),
        (1.0, "a" * 64),
        (1, "A" * 64),
        (1, "a" * 63),
    ],
)
def test_service_rejects_non_strict_revision_and_digest(db, revision, digest):
    task_id, _, _, _ = create(db)
    with pytest.raises(ResearchTaskError, match="model_plan_invalid"):
        decide_model_plan(
            db.app,
            db.a.context,
            task_id,
            revision,
            digest,
            "rejected",
            None,
        )
    assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)


def test_owner_and_workspace_isolation_has_no_side_effects(db):
    task_id, _, _, draft = create(db)
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO memberships(id,workspace_id,user_id,role)
            VALUES (:id,:workspace,:user,'member')
            ON CONFLICT (workspace_id,user_id) DO UPDATE
              SET status='active',version=memberships.version+1
            """),
            {"id": uuid4(), "workspace": db.a.w, "user": db.b.u},
        )
    same_workspace = WorkspaceContext(db.a.w, db.b.u)
    for action in (
        lambda: get_model_plan(db.app, same_workspace, task_id),
        lambda: decide_model_plan(
            db.app,
            same_workspace,
            task_id,
            draft["revision"],
            draft["digest"],
            "rejected",
            None,
        ),
        lambda: get_model_plan(db.app, db.b.context, task_id),
    ):
        with pytest.raises(ResearchTaskError, match="plan_not_found"):
            action()
    assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)
    assert get_model_plan(db.app, db.a.context, task_id)["plan_status"] == "pending_confirmation"


def test_python_and_postgres_full_digest_match_unicode_and_escaping(db, validation_account):
    request = ProfileInput.model_validate(profile_input())
    request.goal = '岗位😀 "引号" \\ 合成目标'
    document = snapshot_document(db, validation_account, request=request)
    expected = model_plan_digest(ModelPlanSnapshot.model_validate(document))
    with db.owner.connect() as conn:
        result = conn.execute(
            text("""
            SELECT cr_model_profile_input_json(CAST(:snapshot AS jsonb)->'request'),
                cr_model_plan_content_json(CAST(:snapshot AS jsonb)->'plan'->'content'),
                cr_model_consent_valid(CAST(:snapshot AS jsonb)->'plan'->'model_consent'),
                cr_model_plan_valid(CAST(:snapshot AS jsonb)),
                cr_model_plan_digest(CAST(:snapshot AS jsonb))
            """),
            {"snapshot": json.dumps(document, ensure_ascii=False)},
        ).one()
        assert tuple(result[:4]) == (True, True, True, True)
        assert result[4] == expected


def test_postgres_account_identity_digest_matches_python(db, validation_account):
    account_id = validation_account
    with db.owner.connect() as conn:
        account = dict(
            conn.execute(
                text("SELECT * FROM model_budget_accounts WHERE id=:id"),
                {"id": account_id},
            )
            .mappings()
            .one()
        )
        actual = conn.scalar(
            text(
                "SELECT cr_model_authorization_digest(a) "
                "FROM model_budget_accounts a WHERE a.id=:id"
            ),
            {"id": account_id},
        )
    assert actual == authorization_digest(account)


PLAN_INVALID_CASES = [
    (("schema_version",), "profile-plan-v1"),
    (("extra",), "forbidden"),
    (("request",), None),
    (("plan",), None),
    (("plan", "model_consent"), None),
    (("plan", "model_consent", "limits"), None),
    (("plan", "model_consent", "pricing"), None),
    (("plan", "model_consent", "authorization"), None),
    (("plan", "model_consent", "quota"), None),
    (("request", "source_urls"), None),
    (("request", "job", "text"), None),
    (("request", "budget", "max_results"), True),
    (("request", "profile"), []),
    (("request", "source_urls"), ["http://127.0.0.1/private.md"]),
    (("request", "source_urls"), [profile_input()["source_urls"][0]] * 2),
    (("request", "job", "origin"), "inferred"),
    (("plan", "revision"), 21),
    (("plan", "status"), "queued"),
    (("plan", "content", "research_questions"), []),
    (("plan", "content", "research_questions"), "not-an-array"),
    (("plan", "content", "gap_questions"), ["x" * 501]),
    (("plan", "content", "extra"), "forbidden"),
    (("plan", "model_consent", "pricing", "pricing_sha256"), "a" * 64),
    (("plan", "model_consent", "pricing", "billing_output_ceiling"), 0),
    (("plan", "model_consent", "limits", "output_ceiling"), 8193),
    (("plan", "model_consent", "limits", "payload_bytes"), True),
    (("plan", "model_consent", "processing", "adapter_version"), "v1"),
    (("plan", "model_consent", "processing", "prompt_sha256"), "A" * 64),
    (("plan", "model_consent", "authorization", "account_id"), "not-a-uuid"),
    (("plan", "model_consent", "authorization", "authorization_version"), " v1"),
    (("plan", "model_consent", "quota", "cost_limit_micro"), 2399),
    (("plan", "model_consent", "quota", "input_token_limit"), 9223372036854775808),
    (("plan", "model_consent", "valid_from"), "2026-02-30T00:00:00Z"),
    (("plan", "model_consent", "valid_from"), "2026-10-23T00:00:00.1Z"),
    (("plan", "model_consent", "data_categories"), ["job_description"]),
    (("plan", "model_consent", "extra"), "forbidden"),
    (("plan", "model_consent", "authorization", "authorization_digest"), DELETE),
]


@pytest.mark.parametrize(("path", "value"), PLAN_INVALID_CASES)
def test_postgres_rejects_every_v2_plan_tampering_shape(db, validation_account, path, value):
    document = copy.deepcopy(snapshot_document(db, validation_account))
    mutate(document, path, value)
    with db.owner.connect() as conn:
        valid = conn.scalar(
            text("SELECT cr_model_plan_valid(CAST(:snapshot AS jsonb))"),
            {"snapshot": json.dumps(document, ensure_ascii=False)},
        )
    assert valid is False


CONFIG_INVALID_CASES = [
    (("config_version",), "model-config-v2"),
    (("allow_network",), 0),
    (("allow_network",), "true"),
    (("allow_network",), DELETE),
    (("max_tokens",), True),
    (("max_tokens",), 8193),
    (("max_output_tokens",), 99),
    (("total_timeout_ms",), 300001),
    (("connect_timeout_ms",), 30001),
    (("max_evidence",), 21),
    (("prompt_version",), "A" * 64),
    (("data_categories",), ["job_description"]),
    (("extra",), "forbidden"),
    (("schema_sha256",), DELETE),
]


@pytest.mark.parametrize(("path", "value"), CONFIG_INVALID_CASES)
def test_postgres_rejects_every_v3_config_tampering_shape(db, validation_account, path, value):
    config = synthetic_config().model_dump(mode="json")
    mutate(config, path, value)
    with db.owner.connect() as conn:
        valid = conn.scalar(
            text("SELECT cr_model_config_v3_valid(CAST(:config AS jsonb))"),
            {"config": json.dumps(config, ensure_ascii=False)},
        )
        assert valid is False
        assert not conn.scalar(text("SELECT cr_model_config_v3_valid(NULL)"))


def test_postgres_accepts_an_explicit_boolean_network_consent(db):
    """0025 relaxes only the value, never the boolean type requirement."""

    with db.owner.connect() as conn:
        for allowed in (False, True):
            config = synthetic_config().model_dump(mode="json")
            config["allow_network"] = allowed
            assert (
                conn.scalar(
                    text("SELECT cr_model_config_v3_valid(CAST(:config AS jsonb))"),
                    {"config": json.dumps(config, ensure_ascii=False)},
                )
                is True
            )
        # Non-boolean shapes stay rejected, including JSON-looking strings.
        for rejected in ("true", 1, 0, None, [], {"value": True}):
            config = synthetic_config().model_dump(mode="json")
            config["allow_network"] = rejected
            assert (
                conn.scalar(
                    text("SELECT cr_model_config_v3_valid(CAST(:config AS jsonb))"),
                    {"config": json.dumps(config, ensure_ascii=False)},
                )
                is False
            )


def test_confirmed_plan_binds_an_explicit_network_consent_to_its_config(db):
    """The opt-in must flow through the same plan/config binding, not around it."""

    # The digest is fixed when the plan is drafted, so the opt-in has to be part
    # of the draft; confirming with a different config is rejected below.
    opted_in = synthetic_config().model_copy(update={"allow_network": True})
    request = ProfileInput.model_validate(profile_input())
    account_id = add_account(db)
    task_id = uuid4()
    draft = create_model_plan(
        db.app,
        db.a.context,
        task_id,
        request,
        account_id,
        opted_in,
        quota(),
    )
    decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        opted_in,
    )
    with db.owner.connect() as conn:
        stored = conn.execute(
            text(
                """
                SELECT b.config_json,c.config_json
                FROM model_run_budgets b
                JOIN model_run_consents c
                  ON c.workspace_id=b.workspace_id AND c.run_id=b.run_id
                WHERE b.workspace_id=:workspace AND b.task_id=:task
                """
            ),
            {"workspace": db.a.w, "task": task_id},
        ).one()
    assert stored[0] == stored[1]
    assert stored[0]["allow_network"] is True
    assert model_counts(db, task_id) == (1, 1, 1, 0, 0, 0)

    # Confirming a default (denied) draft while claiming opt-in must not flip it.
    plain_task, _, _, plain_draft = create(db)
    with pytest.raises(ResearchTaskError, match="model_consent_invalid"):
        decide_model_plan(
            db.app,
            db.a.context,
            plain_task,
            plain_draft["revision"],
            plain_draft["digest"],
            "confirmed",
            opted_in,
        )
    assert model_counts(db, plain_task) == (0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize(
    "change",
    [
        {"config_version": "model-config-v2"},
        {"allow_network": "true"},
        {"max_tokens": 101, "max_output_tokens": 101},
        {"prompt_version": "f" * 64},
        {"total_timeout_ms": 181000},
    ],
)
def test_confirmation_rejects_untrusted_or_mismatched_config_without_writes(db, change):
    task_id, _, _, draft = create(db)
    config = synthetic_config().model_copy(update=change)
    with pytest.raises(ResearchTaskError, match="model_(plan|consent)_invalid"):
        decide_model_plan(
            db.app,
            db.a.context,
            task_id,
            draft["revision"],
            draft["digest"],
            "confirmed",
            config,
        )
    assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize(
    "account_changes",
    [
        {"enabled": False},
        {"blocked": True},
        {"blocked": True, "breached": True},
        {
            "valid_from": datetime(2020, 1, 1, tzinfo=UTC),
            "expires_at": datetime(2020, 1, 2, tzinfo=UTC),
            "authorized_at": datetime(2020, 1, 1, tzinfo=UTC),
        },
    ],
)
def test_confirmation_rechecks_live_account_state(db, account_changes):
    task_id, _, _, draft = create(db, account_changes=account_changes)
    with pytest.raises(ResearchTaskError, match="plan_authorization_denied"):
        decide_model_plan(
            db.app,
            db.a.context,
            task_id,
            draft["revision"],
            draft["digest"],
            "confirmed",
            synthetic_config(),
        )
    assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)


def test_confirmation_rechecks_authorizing_member_revocation(db):
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO memberships(id,workspace_id,user_id,role)
            VALUES (:id,:workspace,:user,'member')
            ON CONFLICT (workspace_id,user_id) DO NOTHING
            """),
            {"id": uuid4(), "workspace": db.a.w, "user": db.b.u},
        )
    task_id, _, _, draft = create(db, account_changes={"authorized_by": db.b.u})
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            UPDATE memberships SET status='revoked',version=version+1
            WHERE workspace_id=:workspace AND user_id=:user
            """),
            {"workspace": db.a.w, "user": db.b.u},
        )
    with pytest.raises(ResearchTaskError, match="plan_authorization_denied"):
        decide_model_plan(
            db.app,
            db.a.context,
            task_id,
            draft["revision"],
            draft["digest"],
            "confirmed",
            synthetic_config(),
        )
    assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)


def test_confirmation_accepts_a_separate_active_maintenance_authorizer(db):
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO memberships(id,workspace_id,user_id,role)
            VALUES (:id,:workspace,:user,'member')
            ON CONFLICT (workspace_id,user_id) DO UPDATE
              SET status='active',version=memberships.version+1
            """),
            {"id": uuid4(), "workspace": db.a.w, "user": db.b.u},
        )
    task_id, _, _, draft = create(db, account_changes={"authorized_by": db.b.u})
    confirmed = decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        synthetic_config(),
    )
    assert confirmed["plan_status"] == "confirmed"
    assert model_counts(db, task_id) == (1, 1, 1, 0, 0, 0)


@pytest.mark.parametrize(
    "failure_table",
    [
        "model_run_budgets",
        "model_run_consents",
        "research_task_events",
        "research_outbox_events",
    ],
)
def test_confirmation_failure_rolls_back_every_group_member(db, failure_table):
    task_id, _, _, draft = create(db)
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            CREATE FUNCTION public.u2_test_fail() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'synthetic U2 failure' USING ERRCODE='23514'; END $$
            """)
        )
        conn.execute(
            text(f"""
            CREATE TRIGGER u2_test_fail BEFORE INSERT ON {failure_table}
            FOR EACH ROW EXECUTE FUNCTION public.u2_test_fail()
            """)
        )
    try:
        with pytest.raises(ResearchTaskError, match="model_consent_invalid"):
            decide_model_plan(
                db.app,
                db.a.context,
                task_id,
                draft["revision"],
                draft["digest"],
                "confirmed",
                synthetic_config(),
            )
        assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)
        with db.owner.connect() as conn:
            assert tuple(
                conn.execute(
                    text("""
                    SELECT t.status,t.model_ledger_required,r.model_ledger_required,
                        r.graph_version,r.input_snapshot->'plan'->>'status'
                    FROM research_tasks t JOIN research_runs r
                      ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                    WHERE t.id=:task
                    """),
                    {"task": task_id},
                ).one()
            ) == ("waiting_user", False, False, "research-v1", "pending_confirmation")
    finally:
        with db.owner.begin() as conn:
            conn.execute(text(f"DROP TRIGGER IF EXISTS u2_test_fail ON public.{failure_table}"))
            conn.execute(text("DROP FUNCTION IF EXISTS public.u2_test_fail()"))


@pytest.mark.parametrize(
    "message,code",
    [
        ("complete background questions before consent", "interaction_answers_required"),
        ("answer batches snapshot invalid", "model_consent_invalid"),
        ("synthetic U2 failure", "model_consent_invalid"),
    ],
)
def test_check_violation_message_separates_pending_answers_from_consent_failure(db, message, code):
    task_id, _, _, draft = create(db)
    with db.owner.begin() as conn:
        conn.execute(
            text(
                """
                CREATE FUNCTION public.u2_test_fail() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION '%s' USING ERRCODE='23514'; END $$;
                """
                % message
            )
        )
        conn.execute(
            text("""
            CREATE TRIGGER u2_test_fail BEFORE INSERT ON model_run_consents
            FOR EACH ROW EXECUTE FUNCTION public.u2_test_fail()
            """)
        )
    try:
        with pytest.raises(ResearchTaskError, match=code):
            decide_model_plan(
                db.app,
                db.a.context,
                task_id,
                draft["revision"],
                draft["digest"],
                "confirmed",
                synthetic_config(),
            )
    finally:
        with db.owner.begin() as conn:
            conn.execute(text("DROP TRIGGER IF EXISTS u2_test_fail ON model_run_consents"))
            conn.execute(text("DROP FUNCTION IF EXISTS public.u2_test_fail()"))


def test_rejection_failure_rolls_back_status_and_event(db):
    task_id, _, _, draft = create(db)
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            CREATE FUNCTION public.u2_reject_fail() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'synthetic U2 rejection failure' USING ERRCODE='23514'; END $$
            """)
        )
        conn.execute(
            text("""
            CREATE TRIGGER u2_reject_fail BEFORE INSERT ON research_task_events
            FOR EACH ROW EXECUTE FUNCTION public.u2_reject_fail()
            """)
        )
    try:
        with pytest.raises(ResearchTaskError, match="model_consent_invalid"):
            decide_model_plan(
                db.app,
                db.a.context,
                task_id,
                draft["revision"],
                draft["digest"],
                "rejected",
                None,
            )
        current = get_model_plan(db.app, db.a.context, task_id)
        assert current["plan_status"] == "pending_confirmation"
        assert current["task_status"] == current["run_status"] == "waiting_user"
        assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)
    finally:
        with db.owner.begin() as conn:
            conn.execute(
                text("DROP TRIGGER IF EXISTS u2_reject_fail ON public.research_task_events")
            )
            conn.execute(text("DROP FUNCTION IF EXISTS public.u2_reject_fail()"))


def test_confirmed_consent_is_immutable_and_executor_privileges_are_minimal(db):
    task_id, _, _, draft = create(db)
    decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        synthetic_config(),
    )
    with pytest.raises(DBAPIError), db.owner.begin() as conn:
        conn.execute(
            text("UPDATE model_run_consents SET plan_revision=2 WHERE task_id=:task"),
            {"task": task_id},
        )
    with pytest.raises(DBAPIError), db.owner.begin() as conn:
        conn.execute(
            text("DELETE FROM model_run_consents WHERE task_id=:task"),
            {"task": task_id},
        )
    with db.owner.connect() as conn:
        assert tuple(
            conn.execute(
                text("""
                SELECT relrowsecurity,relforcerowsecurity
                FROM pg_class WHERE oid='public.model_run_consents'::regclass
                """)
            ).one()
        ) == (True, True)
        for table, expected in (
            ("model_run_consents", (True, True, False, False, False)),
            ("model_run_budgets", (True, True, False, False, False)),
            ("model_budget_accounts", (True, False, False, False, False)),
            ("tool_attempts", (False, False, False, False, False)),
            ("usage_ledger", (False, False, False, False, False)),
            ("approvals", (False, False, False, False, False)),
        ):
            actual = tuple(
                conn.scalar(
                    text(
                        "SELECT has_table_privilege('cr_model_consent_executor',:table,:privilege)"
                    ),
                    {"table": table, "privilege": privilege},
                )
                for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
            )
            assert actual == expected
        assert conn.scalar(
            text(
                "SELECT has_column_privilege("
                "'cr_model_consent_executor','research_tasks','status','UPDATE')"
            )
        )
        assert not conn.scalar(
            text(
                "SELECT has_column_privilege("
                "'cr_model_consent_executor','research_tasks','goal','UPDATE')"
            )
        )
        assert conn.scalar(
            text("""
            SELECT NOT EXISTS (
                SELECT 1 FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
            FROM pg_roles r WHERE rolname='cr_model_consent_executor'
            """)
        )


def test_confirmed_v2_control_owner_guard_and_resume(db):
    task_id, _, _, draft = create(db)
    decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        synthetic_config(),
    )
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO memberships(id,workspace_id,user_id,role)
            VALUES (:id,:workspace,:user,'member')
            ON CONFLICT (workspace_id,user_id) DO UPDATE
              SET status='active',version=memberships.version+1
            """),
            {"id": uuid4(), "workspace": db.a.w, "user": db.b.u},
        )
    other = WorkspaceContext(db.a.w, db.b.u)
    before = get_model_plan(db.app, db.a.context, task_id)
    for action in (
        lambda: request_pause(db.app, other, task_id),
        lambda: request_cancel(db.app, other, task_id),
        lambda: resume_task(db.app, other, task_id),
    ):
        with pytest.raises(ResearchTaskError, match="task_not_found"):
            action()
        assert get_model_plan(db.app, db.a.context, task_id)["history"] == before["history"]
    request_pause(db.app, db.a.context, task_id)
    assert get_model_plan(db.app, db.a.context, task_id)["task_status"] == "paused"
    resume_task(db.app, db.a.context, task_id)
    lease = claim_run(
        db.app, db.a.context, UUID(draft["run_id"]), "synthetic", expected_delivery_no=1
    )
    mark_run_finished(db.app, db.a.context, lease, "failed", "synthetic_stop")


def test_confirmed_v2_fails_closed_without_model_before_report(db, monkeypatch):
    task_id, _, _, draft = create(db)
    confirmed = decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        synthetic_config(),
    )
    lease = claim_run(db.app, db.a.context, UUID(confirmed["run_id"]), "synthetic-v2-worker")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.setenv("research_model_dir", "")
    # This case asserts the no-model path. A developer machine with the real
    # model key exported would otherwise take the network route first.
    monkeypatch.setenv("chat_api_key", "")
    monkeypatch.setenv("embedding_provider", "")
    monkeypatch.setenv("embedding_api_key", "")
    result = execute_claimed_run(db.app, db.a.context, lease)
    assert result["error"] == "model_unavailable"
    assert get_model_plan(db.app, db.a.context, task_id)["task_status"] == "failed"
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM research_reports WHERE run_id=:run"),
                {"run": lease.run_id},
            )
            == 0
        )
    assert model_counts(db, task_id) == (1, 1, 1, 0, 0, 0)


def test_app_cannot_direct_write_switch_role_or_bypass_owner(db):
    task_id, _, _, draft = create(db)
    with db.owner.connect() as conn:
        consent_privileges = tuple(
            conn.scalar(
                text("SELECT has_table_privilege('cr_app','model_run_consents',:p)"),
                {"p": privilege},
            )
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
        )
        assert consent_privileges == (True, False, False, False, False)
        assert conn.scalar(
            text("""
            SELECT NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
                AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
            FROM pg_roles WHERE rolname='cr_model_consent_executor'
            """)
        )
    with pytest.raises(DBAPIError), workspace_session(db.app, db.a.context) as session:
        session.execute(text("SET ROLE cr_model_consent_executor"))
    with pytest.raises(DBAPIError), workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("""
            UPDATE research_runs
            SET input_snapshot=jsonb_set(input_snapshot,'{plan,status}','"confirmed"'::jsonb)
            WHERE id=:run
            """),
            {"run": UUID(draft["run_id"])},
        )
    with pytest.raises(DBAPIError), workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("""
            INSERT INTO model_run_consents(
                workspace_id,run_id,task_id,account_id,plan_revision,plan_digest,
                consent_version,consent_json,consent_sha256,config_json,config_sha256,
                pricing_sha256,authorization_digest,valid_from,expires_at,confirmed_by,confirmed_at)
            VALUES (:workspace,:run,:task,:account,1,:digest,'model-consent-v1',
                '{}'::jsonb,:digest,'{}'::jsonb,:digest,:digest,:digest,now(),now(),:actor,now())
            """),
            {
                "workspace": db.a.w,
                "run": UUID(draft["run_id"]),
                "task": task_id,
                "account": uuid4(),
                "digest": "a" * 64,
                "actor": db.a.u,
            },
        )
    assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)


def test_maintenance_direct_budget_stitch_is_rejected_at_commit(db):
    task_id, account_id, _, draft = create(db)
    consent = draft["snapshot"]["plan"]["model_consent"]
    config = synthetic_config().model_dump(mode="json")
    with pytest.raises(DBAPIError), db.owner.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO model_run_budgets(
                workspace_id,run_id,task_id,account_id,plan_schema,plan_revision,
                plan_digest,authorization_digest,authorized_by,authorized_at,
                config_json,config_sha256,request_limit,input_token_limit,
                output_token_limit,cost_limit_micro)
            VALUES (:workspace,:run,:task,:account,'profile-plan-v2',:revision,
                :digest,:authorization_digest,:actor,now(),CAST(:config AS jsonb),
                :config_sha256,:request_limit,:input_token_limit,
                :output_token_limit,:cost_limit_micro)
            """),
            {
                "workspace": db.a.w,
                "run": UUID(draft["run_id"]),
                "task": task_id,
                "account": account_id,
                "revision": draft["revision"],
                "digest": draft["digest"],
                "authorization_digest": consent["authorization"]["authorization_digest"],
                "actor": db.a.u,
                "config": json.dumps(config, ensure_ascii=False),
                "config_sha256": canonical_sha256(config),
                "request_limit": consent["quota"]["request_limit"],
                "input_token_limit": consent["quota"]["input_token_limit"],
                "output_token_limit": consent["quota"]["output_token_limit"],
                "cost_limit_micro": consent["quota"]["cost_limit_micro"],
            },
        )
    assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)


def test_concurrent_double_confirmation_reuses_one_atomic_group(db):
    task_id, _, _, draft = create(db)
    engine = create_engine(db.app.url, pool_size=4, max_overflow=0, hide_parameters=True)
    barrier = threading.Barrier(2, timeout=10)

    def confirm():
        barrier.wait()
        return decide_model_plan(
            engine,
            db.a.context,
            task_id,
            draft["revision"],
            draft["digest"],
            "confirmed",
            synthetic_config(),
        )

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [future.result() for future in (pool.submit(confirm), pool.submit(confirm))]
    finally:
        engine.dispose()
    assert results[0] == results[1]
    assert model_counts(db, task_id) == (1, 1, 1, 0, 0, 0)


@pytest.mark.parametrize("competing_decision", ["revision", "rejected"])
def test_confirmation_races_with_revision_or_rejection(db, competing_decision):
    task_id, account_id, _, draft = create(db)
    engine = create_engine(db.app.url, pool_size=4, max_overflow=0, hide_parameters=True)
    content = PlanContent.model_validate(draft["snapshot"]["plan"]["content"])
    content.gap_questions = ["并发修订后的合成问题？"]
    barrier = threading.Barrier(2, timeout=10)

    def confirm():
        barrier.wait()
        return decide_model_plan(
            engine,
            db.a.context,
            task_id,
            draft["revision"],
            draft["digest"],
            "confirmed",
            synthetic_config(),
        )

    def compete():
        barrier.wait()
        if competing_decision == "revision":
            return revise_model_plan(
                engine,
                db.a.context,
                task_id,
                draft["revision"],
                content,
                account_id,
                synthetic_config(),
                quota(),
            )
        return decide_model_plan(
            engine,
            db.a.context,
            task_id,
            draft["revision"],
            draft["digest"],
            "rejected",
            None,
        )

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(confirm), pool.submit(compete)]
            outcomes = []
            for future in futures:
                try:
                    outcomes.append(future.result())
                except ResearchTaskError as exc:
                    outcomes.append(exc.code)
    finally:
        engine.dispose()
    assert sum(isinstance(item, dict) for item in outcomes) == 1
    final = get_model_plan(db.app, db.a.context, task_id)
    if final["plan_status"] == "confirmed":
        assert model_counts(db, task_id) == (1, 1, 1, 0, 0, 0)
    elif final["plan_status"] == "rejected":
        assert final["revision"] == 1
        assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)
    else:
        assert final["plan_status"] == "pending_confirmation" and final["revision"] == 2
        assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)


def test_upgrade_from_0015_to_head_adds_hardened_consent_schema(db):
    admin = os.getenv("db_test_admin_url")
    assert admin
    admin_url = make_url(admin).set(drivername="postgresql+psycopg")
    database = "cr_u2_upgrade_" + uuid4().hex[:12]
    provisioner = create_engine(admin_url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    try:
        with provisioner.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{database}"')
    finally:
        provisioner.dispose()
    owner = create_engine(admin_url.set(database=database), hide_parameters=True)
    try:
        with owner.begin() as conn:
            migration(conn, "0015_model_reuse_binding")
            assert (
                conn.scalar(text("SELECT version_num FROM alembic_version"))
                == "0015_model_reuse_binding"
            )
            migration(conn)
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == BASELINE_REVISION
            assert conn.scalar(text("SELECT to_regclass('public.model_run_consents') IS NOT NULL"))
    finally:
        owner.dispose()
