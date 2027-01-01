"""Real isolated PostgreSQL preparation-to-plan contracts; synthetic business data."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest
from cr_core.config import Settings
from cr_core.learning_catalog import reviewed_learning_document
from cr_core.memory.service import (
    CreateFact,
    FactDecision,
    FactReference,
    MemoryError,
    create_fact,
    decide_fact,
    list_facts,
)
from cr_core.preferences import SaveMemoryReuse, save_memory_reuse
from cr_core.preparation_execution import (
    PreparationSourceMissing,
    _select_sources,
    convert_preparation_plan,
)
from cr_core.preparation_plans import (
    CreatePreparationPlan,
    PreparationPlanError,
    create_preparation_plan,
    get_preparation_plan,
    list_preparation_drafts,
)
from cr_core.profile import ReplaceProfile, replace_profile
from cr_core.profile_entry import normalize_profile_content
from cr_core.research.planning import PlanContent, PlanSnapshot, ProfileInput
from cr_core.research.plans import create_plan, decide_plan, get_plan, revise_plan
from cr_core.research.preparation_report import PreparationFocus
from cr_core.research.report import load_report
from cr_core.research.tasks import FencedRunError, ResearchTaskError, claim_run, get_task
from cr_core.research.user_questions import questions_for_focus
from cr_core.roles import save_role
from cr_core.saved_resources import SaveResource, remove_resource, save_resource
from cr_core.sources.publication import SnapshotObjects, publish_bundle
from cr_core.sources.retrieval import search_keywords
from cr_core.sources.snapshot import SourceError
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import text
from test_database import db as db
from test_memory_storage import memory_upgrade
from test_roles import new_identity, role_request
from test_source_publication import SyntheticS3
from test_source_publication import artifact as artifact

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def isolated_workspace(db):
    saved = db.a
    workspace = uuid4()
    with db.owner.begin() as c:
        c.execute(
            text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic preparation')"),
            {"w": workspace},
        )
        c.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
            ),
            {"id": uuid4(), "w": workspace, "u": saved.u},
        )
    db.a = SimpleNamespace(w=workspace, u=saved.u, context=WorkspaceContext(workspace, saved.u))
    try:
        yield
    finally:
        db.a = saved


def source(
    db,
    identity,
    artifact,
    *,
    content="LangGraph durable execution checkpoint recovery",
    path=None,
    commit="a" * 40,
    store=None,
):
    store = store or SnapshotObjects(SyntheticS3(db.app), "synthetic-private-bucket")
    run, snapshot, _ = artifact(content, path=path, commit=commit, max_chars=200)
    return publish_bundle(run, db.app, identity, store), snapshot, store


def convert(db, identity, draft):
    return convert_preparation_plan(db.app, identity, UUID(draft["id"]), draft["digest"])


def outbox_count(db, task):
    with db.owner.connect() as c:
        return c.scalar(
            text("SELECT count(*) FROM research_outbox_events WHERE task_id=:t"),
            {"t": UUID(task["task_id"])},
        )


def preparation(db, identity=None, *, deliverables=None):
    identity = identity or new_identity(db)
    role = save_role(
        db.app,
        identity,
        role_request(uuid4(), 0, title="LangGraph 应用工程师").model_copy(
            update={"description": "LangGraph durable execution\ncheckpoint recovery"}
        ),
    )
    profile = replace_profile(
        db.app,
        identity,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=0,
            content={"basics": {"summary": "开发 LangGraph 应用"}},
        ),
    )
    draft = create_preparation_plan(
        db.app,
        identity,
        CreatePreparationPlan(
            request_id=uuid4(),
            role_id=role["id"],
            role_revision=1,
            role_sha256=role["content_sha256"],
            profile_revision=1,
            profile_sha256=profile["content_sha256"],
            deliverables=deliverables or ["gap_report", "interview_checklist"],
            time_budget_seconds=600,
        ),
    )
    return identity, draft


@pytest.fixture(scope="module")
def with_memory(db):
    with db.owner.begin() as connection:
        memory_upgrade(connection)


def test_preparation_memory_selection_is_owner_bound_and_copied_into_the_review(
    db, artifact, with_memory
):
    identity, baseline = preparation(db)
    source(db, identity, artifact)
    role, profile = (baseline["snapshot"][key] for key in ("role", "profile"))
    picked, unpicked = [
        create_fact(
            db.app,
            identity,
            CreateFact(
                id=uuid4(),
                statement=statement,
                evidence_status="self_reported",
                confirmed=True,
            ),
        )
        for statement in ("Prepared a durable recovery runbook", "Unselected practice exercise")
    ]
    request = CreatePreparationPlan(
        request_id=uuid4(),
        role_id=role["id"],
        role_revision=role["revision"],
        role_sha256=role["sha256"],
        profile_revision=profile["revision"],
        profile_sha256=profile["sha256"],
        deliverables=["gap_report"],
        time_budget_seconds=600,
        memory_references=[{"id": picked["id"], "revision": picked["revision"]}],
    )
    with pytest.raises(MemoryError, match="memory_reuse_disabled"):
        create_preparation_plan(db.app, identity, request)
    save_memory_reuse(db.app, identity, SaveMemoryReuse(enabled=True, expected_revision=0))
    foreign = create_fact(
        db.app,
        db.b.context,
        CreateFact(
            id=uuid4(),
            statement="Other workspace memory",
            evidence_status="self_reported",
            confirmed=True,
        ),
    )
    with pytest.raises(MemoryError, match="memory_selection_stale"):
        create_preparation_plan(
            db.app,
            identity,
            request.model_copy(
                update={
                    "memory_references": [FactReference(id=foreign["id"], revision=1)],
                }
            ),
        )
    draft = create_preparation_plan(db.app, identity, request)
    assert draft == create_preparation_plan(db.app, identity, request)
    assert draft["snapshot"]["memory_selection"] == [
        {
            "id": str(picked["id"]),
            "revision": 1,
            "statement": picked["statement"],
            "excerpt": None,
            "evidence_status": "self_reported",
        }
    ]
    with pytest.raises(PreparationPlanError, match="preparation_request_id_conflict"):
        create_preparation_plan(
            db.app, identity, request.model_copy(update={"memory_references": []})
        )
    another = create_preparation_plan(
        db.app, identity, request.model_copy(update={"request_id": uuid4()})
    )
    review = convert(db, identity, draft)
    facts = review["snapshot"]["request"]["profile"]
    assert facts[-1] == {
        "statement": picked["statement"],
        "excerpt": None,
        "evidence_status": "self_reported",
    }
    assert all(item["statement"] != unpicked["statement"] for item in facts)
    assert (
        review["snapshot"]["plan"]["status"] == "pending_confirmation"
        and outbox_count(db, review) == 0
    )
    decide_fact(db.app, identity, picked["id"], FactDecision(expected_revision=1))
    assert convert(db, identity, draft) == review
    with pytest.raises(MemoryError, match="memory_selection_stale"):
        convert(db, identity, another)

    def usage(fact):
        return next(row for row in list_facts(db.app, identity)["facts"] if row["id"] == fact["id"])

    task_id, run_id = UUID(review["task_id"]), UUID(review["run_id"])
    assert usage(picked)["last_used_at"] is None
    decide_plan(
        db.app,
        identity,
        task_id,
        review["snapshot"]["plan"]["revision"],
        review["digest"],
        "confirmed",
    )
    assert usage(picked)["last_used_at"] is None
    claim_run(db.app, identity, run_id, "synthetic-memory-usage")
    assert usage(picked)["last_used_at"] is not None
    assert usage(picked)["last_used_task_id"] == task_id
    assert usage(unpicked)["last_used_at"] is None
    assert usage(unpicked)["last_used_task_id"] is None


def test_long_background_converts_without_losing_saved_experiences(db, artifact):
    from cr_core.profile import get_profile

    identity, first = preparation(db)
    source(db, identity, artifact)
    content = {
        "basics": {"summary": "LangGraph durable execution"},
        "work": [
            {"id": f"work-{i}", "title": f"经历{i}", "description": "checkpoint recovery " + str(i)}
            for i in range(20)
        ],
    }
    profile = replace_profile(
        db.app, identity, ReplaceProfile(request_id=uuid4(), expected_revision=1, content=content)
    )
    role = first["snapshot"]["role"]
    draft = create_preparation_plan(
        db.app,
        identity,
        CreatePreparationPlan(
            request_id=uuid4(),
            role_id=role["id"],
            role_revision=role["revision"],
            role_sha256=role["sha256"],
            profile_revision=profile["revision"],
            profile_sha256=profile["content_sha256"],
            deliverables=["gap_report"],
            time_budget_seconds=600,
        ),
    )
    task = convert(db, identity, draft)
    assert task["snapshot"]["preparation"]["background_fragments_total"] == 21
    assert len(task["snapshot"]["request"]["profile"]) == 12
    restored = get_plan(db.app, identity, UUID(task["task_id"]))
    assert {key: value for key, value in restored.items() if key != "history"} == task
    assert len(restored["history"]) == 1
    stored = get_profile(db.app, identity)["content"]
    assert stored == normalize_profile_content(content)
    assert all(
        {"id": item["id"], "title": item["title"], "description": item["description"]}
        == {
            "id": stored_item["id"],
            "title": stored_item["title"],
            "description": stored_item["description"],
        }
        for item, stored_item in zip(content["work"], stored["work"], strict=True)
    )
    confirmed = decide_plan(db.app, identity, UUID(task["task_id"]), 1, task["digest"], "confirmed")
    assert confirmed["task_status"] == "queued"


def test_followup_answer_suppresses_repeated_background_question(db):
    identity, first = preparation(db)
    role, profile = (first["snapshot"][key] for key in ("role", "profile"))
    task_id, run_id = uuid4(), uuid4()
    body = {
        "adapter": "deepseek-strict-preparation-report-v5",
        "preparation": {
            "sections": [
                {
                    "items": [
                        {
                            "requirement_line": 2,
                            "answer_status": "has_experience",
                            "actions": ["经历追问：你如何判断恢复成功？"],
                        }
                    ]
                }
            ]
        },
    }
    with db.owner.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO research_tasks(workspace_id,id,owner_id,goal,status) "
                "VALUES (:w,:t,:u,'synthetic followup','waiting_user')"
            ),
            {"w": identity.workspace_id, "t": task_id, "u": identity.actor_id},
        )
        connection.execute(
            text(
                "INSERT INTO research_runs(workspace_id,id,task_id,generation,status,"
                "graph_version,input_snapshot,budget) VALUES "
                "(:w,:r,:t,1,'waiting_user','research-v1',CAST(:snapshot AS jsonb),'{}'::jsonb)"
            ),
            {
                "w": identity.workspace_id,
                "r": run_id,
                "t": task_id,
                "snapshot": json.dumps(
                    {"preparation": {"role_id": role["id"], "role_revision": role["revision"]}}
                ),
            },
        )
        connection.execute(
            text("UPDATE research_tasks SET current_run_id=:r WHERE workspace_id=:w AND id=:t"),
            {"w": identity.workspace_id, "r": run_id, "t": task_id},
        )
        connection.execute(
            text(
                "INSERT INTO research_reports(workspace_id,id,task_id,run_id,revision,"
                "schema_version,body_json) VALUES "
                "(:w,:id,:t,:r,1,'research-report-v1',CAST(:body AS jsonb))"
            ),
            {
                "w": identity.workspace_id,
                "id": uuid4(),
                "t": task_id,
                "r": run_id,
                "body": json.dumps(body),
            },
        )
    followup = create_preparation_plan(
        db.app,
        identity,
        CreatePreparationPlan(
            request_id=uuid4(),
            role_id=role["id"],
            role_revision=role["revision"],
            role_sha256=role["sha256"],
            profile_revision=profile["revision"],
            profile_sha256=profile["sha256"],
            deliverables=["gap_report"],
            time_budget_seconds=600,
            followup_task_id=task_id,
            followup_answers=[{"line": 2, "answer": "检查恢复后的事件日志。"}],
        ),
    )
    focus = [
        PreparationFocus.model_validate(item) for item in followup["snapshot"]["preparation_focus"]
    ]
    answered = next(item for item in focus if item.line == 2)
    assert answered.self_report_status == "has_experience"
    assert answered.skip_background_question is True
    assert 2 not in {question.requirement_line for question in questions_for_focus(focus)}


def test_draft_read_recovers_original_versions_and_isolates_owner_and_workspace(db):
    identity, draft = preparation(db)
    plan_id = UUID(draft["id"])
    assert get_preparation_plan(db.app, identity, plan_id) == draft
    replace_profile(
        db.app,
        identity,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=1,
            content={"basics": {"summary": "新背景"}},
        ),
    )
    assert get_preparation_plan(db.app, identity, plan_id) == draft
    for caller in (new_identity(db), db.b.context):
        with pytest.raises(PreparationPlanError, match="preparation_plan_not_found"):
            get_preparation_plan(db.app, caller, plan_id)
    with pytest.raises(PreparationPlanError, match="preparation_plan_not_found"):
        get_preparation_plan(db.app, identity, uuid4())


def test_draft_read_rejects_corruption(db):
    identity, draft = preparation(db)
    with db.owner.begin() as connection:
        connection.execute(
            text("UPDATE interview_preparation_plans SET snapshot_sha256=:hash WHERE id=:id"),
            {"hash": "0" * 64, "id": UUID(draft["id"])},
        )
    with pytest.raises(PreparationPlanError, match="preparation_snapshot_corrupt"):
        get_preparation_plan(db.app, identity, UUID(draft["id"]))
    with pytest.raises(PreparationPlanError, match="preparation_snapshot_corrupt"):
        list_preparation_drafts(db.app, identity)


def test_draft_catalog_is_owner_scoped_stable_frozen_and_limited(db):
    identity, first = preparation(db)
    role, profile = (first["snapshot"][key] for key in ("role", "profile"))
    drafts = [first]
    for _ in range(12):
        drafts.append(
            create_preparation_plan(
                db.app,
                identity,
                CreatePreparationPlan(
                    request_id=uuid4(),
                    role_id=role["id"],
                    role_revision=role["revision"],
                    role_sha256=role["sha256"],
                    profile_revision=profile["revision"],
                    profile_sha256=profile["sha256"],
                    deliverables=["gap_report", "interview_checklist"],
                    time_budget_seconds=600,
                ),
            )
        )
    foreign_identity, foreign_draft = preparation(db)

    def summary(draft):
        return {
            "id": UUID(draft["id"]),
            "role_id": UUID(draft["snapshot"]["role"]["id"]),
            "role_title": draft["snapshot"]["role"]["title"],
            "role_company": draft["snapshot"]["role"]["company"],
            "created_at": draft["created_at"],
        }

    expected = sorted(
        (summary(draft) for draft in drafts),
        key=lambda item: (item["created_at"], str(item["id"])),
        reverse=True,
    )[:12]
    assert list_preparation_drafts(db.app, identity) == expected
    assert list_preparation_drafts(db.app, identity) == expected
    assert list_preparation_drafts(db.app, foreign_identity) == [summary(foreign_draft)]
    assert list_preparation_drafts(db.app, db.b.context) == []

    frozen = drafts[-1]
    role = frozen["snapshot"]["role"]
    save_role(
        db.app,
        identity,
        role_request(UUID(role["id"]), role["revision"], title="更新后的岗位标题"),
    )
    assert list_preparation_drafts(db.app, identity) == expected


def test_draft_catalog_excludes_legacy_and_model_current_runs(db, artifact):
    from test_model_plan_consent import add_account, quota
    from test_preparation_model_conversion import config

    identity, legacy_draft = preparation(db, identity=db.a.context)
    role, profile = (legacy_draft["snapshot"][key] for key in ("role", "profile"))
    model_draft = create_preparation_plan(
        db.app,
        identity,
        CreatePreparationPlan(
            request_id=uuid4(),
            role_id=role["id"],
            role_revision=role["revision"],
            role_sha256=role["sha256"],
            profile_revision=profile["revision"],
            profile_sha256=profile["sha256"],
            deliverables=["gap_report", "interview_checklist"],
            time_budget_seconds=600,
        ),
    )
    source(db, identity, artifact)

    convert(db, identity, legacy_draft)
    convert_preparation_plan(
        db.app,
        identity,
        UUID(model_draft["id"]),
        model_draft["digest"],
        model_account_id=add_account(db),
        model_config=config(),
        model_quota=quota(),
    )
    with db.owner.connect() as connection:
        schemas = set(
            connection.scalars(
                text(
                    """
                    SELECT r.input_snapshot->>'schema_version'
                    FROM research_tasks t JOIN research_runs r
                      ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                    WHERE t.workspace_id=:workspace AND t.owner_id=:actor
                    """
                ),
                {"workspace": identity.workspace_id, "actor": identity.actor_id},
            )
        )
    assert schemas == {"profile-plan-v1", "profile-plan-v2"}
    with pytest.raises(PreparationPlanError, match="preparation_plan_conflict"):
        convert(db, identity, model_draft)
    assert list_preparation_drafts(db.app, identity) == []


def test_evidence_only_conversion_requires_existing_sources_and_confirmation(
    db, artifact, authenticate_as, monkeypatch, tmp_path
):
    from cr_api import main
    from fastapi.testclient import TestClient
    from test_api import research_settings

    identity, draft = preparation(db)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        preparation_model_policy_file=tmp_path / "missing.json",
    )
    monkeypatch.setattr(main, "load_or_create_local_auth_secret", lambda _: b"synthetic" * 4)
    headers = {**authenticate_as(identity), "Origin": "http://127.0.0.1:3000"}
    path = f"/v1/interview-preparation-plans/{draft['id']}/research-plan"
    body = {"digest": draft["digest"]}
    with TestClient(main.create_app(settings), base_url="http://127.0.0.1:8000") as client:
        unavailable = client.post(path, headers=headers, json=body)
        assert unavailable.status_code == 503
        assert unavailable.json()["error"]["code"] == "PREPARATION_MODEL_UNAVAILABLE"
        body["use_model"] = False
        missing = client.post(path, headers=headers, json=body)
        assert missing.status_code == 422
        assert missing.json()["error"]["code"] == "NO_RELEVANT_PUBLISHED_SOURCE"
        source(db, identity, artifact)
        converted = client.post(path, headers=headers, json=body)
        assert converted.status_code == 201
        plan = converted.json()
        assert plan["snapshot"]["schema_version"] == "profile-plan-v1"
        assert client.post(path, headers=headers, json=body).json() == plan
        assert outbox_count(db, plan) == 0
        approved = client.post(
            f"/v1/research-tasks/{plan['task_id']}/plan/decision",
            json={"revision": 1, "digest": plan["digest"], "decision": "confirmed"},
            headers=headers,
        )
        assert approved.status_code == 200
        assert outbox_count(db, plan) == 1


def test_conversion_is_atomic_concurrent_idempotent_and_confirmed_once(db, artifact):
    identity, draft = preparation(db)
    published, snapshot, _ = source(db, identity, artifact)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: convert(db, identity, draft), range(2)))
    task = results[0]
    assert results[1] == task and task["task_status"] == "waiting_user"
    plan = PlanSnapshot.model_validate(task["snapshot"])
    assert plan.preparation.draft_id == UUID(draft["id"])
    assert plan.preparation.deliverables == draft["snapshot"]["deliverables"]
    assert plan.preparation.source_version_ids == [published.source_version_id]
    assert plan.preparation.retrieval_strategy == "published-keyword-v1"
    assert plan.request.source_urls == [snapshot.metadata.request_url]
    assert plan.plan.content.budget.timeout_seconds == 600
    assert outbox_count(db, task) == 0
    with pytest.raises(ResearchTaskError):
        claim_run(db.app, identity, UUID(task["run_id"]), "unconfirmed-test")
    content = PlanContent.model_validate(task["snapshot"]["plan"]["content"])
    for field, value in (
        ("budget", content.budget.model_copy(update={"timeout_seconds": 1200})),
        ("source_urls", [snapshot.metadata.request_url.replace("a" * 40, "b" * 40)]),
    ):
        edited = content.model_copy(update={field: value})
        with pytest.raises(ResearchTaskError, match="preparation_settings_immutable"):
            revise_plan(db.app, identity, UUID(task["task_id"]), 1, edited)
    replace_profile(
        db.app,
        identity,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=1,
            content={"basics": {"summary": "后来更新的背景"}},
        ),
    )
    assert convert(db, identity, draft) == task
    for caller in (new_identity(db), db.b.context):
        with pytest.raises(PreparationPlanError, match="preparation_plan_not_found"):
            convert(db, caller, draft)
    with pytest.raises(ResearchTaskError, match="plan_version_conflict"):
        decide_plan(db.app, identity, UUID(task["task_id"]), 1, "0" * 64, "confirmed")
    confirmed = decide_plan(db.app, identity, UUID(task["task_id"]), 1, task["digest"], "confirmed")
    assert confirmed["task_status"] == "queued" and outbox_count(db, task) == 1
    assert (
        decide_plan(db.app, identity, UUID(task["task_id"]), 1, task["digest"], "confirmed")
        == confirmed
    )
    assert convert(db, identity, draft) == confirmed and outbox_count(db, task) == 1


@pytest.mark.parametrize(
    "case,code",
    [
        ("none", "no_relevant_published_source"),
        ("unrelated", "no_relevant_published_source"),
        ("wrong_digest", "preparation_context_stale"),
        ("stale", "preparation_context_stale"),
        ("corrupt", "preparation_snapshot_corrupt"),
    ],
)
def test_conversion_rejects_without_partial_task(db, artifact, case, code):
    identity, draft = preparation(db)
    if case != "none":
        source(
            db,
            identity,
            artifact,
            content="unrelated gardening flowers"
            if case == "unrelated"
            else "LangGraph durable execution checkpoint recovery",
        )
    if case == "wrong_digest":
        draft = {**draft, "digest": "0" * 64}
    if case == "stale":
        replace_profile(
            db.app,
            identity,
            ReplaceProfile(
                request_id=uuid4(), expected_revision=1, content={"basics": {"summary": "新背景"}}
            ),
        )
    if case == "corrupt":
        with db.owner.begin() as c:
            # Corrupt content without changing its saved hash, exercising integrity rather than staleness.
            c.execute(
                text(
                    'UPDATE profile_versions SET content_json=\'{"basics":{"summary":"corrupt"}}\'::jsonb WHERE id=:id'
                ),
                {"id": UUID(draft["snapshot"]["profile"]["version_id"])},
            )
    with pytest.raises(PreparationPlanError, match=code):
        convert(db, identity, draft)
    with db.owner.connect() as c:
        assert (
            c.scalar(
                text("SELECT count(*) FROM research_tasks WHERE workspace_id=:w"),
                {"w": identity.workspace_id},
            )
            == 0
        )


def test_reviewed_sources_pass_model_plan_sql_contract(db):
    # This SQL contract check does not fetch the synthetic FastAPI commit.
    fastapi = f"https://raw.githubusercontent.com/fastapi/fastapi/{'a' * 40}/"
    react = (
        "https://raw.githubusercontent.com/react/react/89d7b2b4afda0e557dca094fa571779259e853db/"
    )
    spring = (
        "https://raw.githubusercontent.com/spring-projects/spring-petclinic/"
        "500158f732419217507c7656904b8e6aa1bcc0d6/"
    )
    cases = (
        (react + "README.md", react + "OTHER.md"),
        (spring + "README.md", spring + "OTHER.md"),
        (fastapi + "docs/en/docs/tutorial/first-steps.md", fastapi + "README.md"),
    )
    with db.app.connect() as connection:
        for url, outside_allowed_path in cases:
            assert (
                connection.scalar(
                    text("SELECT public.cr_model_url_json(to_jsonb(CAST(:url AS text)))"),
                    {"url": url},
                )
                is True
            )
            for invalid in (outside_allowed_path, url + "?extra=1"):
                assert (
                    connection.scalar(
                        text("SELECT public.cr_model_url_json(to_jsonb(CAST(:url AS text)))"),
                        {"url": invalid},
                    )
                    is False
                )
        assert connection.scalar(text("SELECT public.cr_model_consent_ready()")) is True


def test_source_selection_rejects_generic_overlap_for_another_technical_topic(db, artifact):
    identity = db.a.context
    source(db, identity, artifact, content="LangGraph workflow development and automation.")
    with workspace_session(db.app, identity, read_only=True) as session:
        with pytest.raises(PreparationPlanError, match="no_relevant_published_source"):
            _select_sources(
                session,
                identity,
                {"title": "Spring Boot engineer", "description": "Java development and automation"},
            )
        urls, _ = _select_sources(
            session,
            identity,
            {"title": "LangGraph engineer", "description": "Workflow development and automation"},
        )
        assert len(urls) == 1


def test_preparation_can_use_published_sources_without_reusing_saved_sources(db, artifact):
    from cr_core.preferences import SavePreferences, save_preferences

    identity = new_identity(db)
    save_preferences(
        db.app, identity, SavePreferences(expected_revision=0, use_saved_sources=False)
    )
    identity, draft = preparation(db, identity)
    pinned, snapshot, store = source(db, identity, artifact)
    save_resource(
        db.app,
        identity,
        uuid4(),
        SaveResource(
            expected_revision=0,
            title="Saved checkpoint",
            url=snapshot.metadata.request_url,
            source_id=pinned.source_id,
            source_version_id=pinned.source_version_id,
        ),
    )
    with pytest.raises(PreparationPlanError, match="no_relevant_published_source"):
        convert(db, identity, draft)
    other, _, _ = source(db, identity, artifact, store=store, path="other.md")
    frozen = convert(db, identity, draft)["snapshot"]
    assert frozen["preparation"]["source_version_ids"] == [str(other.source_version_id)]


def test_preparation_prefers_the_version_saved_by_the_current_owner(db, artifact):
    identity, draft = preparation(db)
    original, snapshot, store = source(db, identity, artifact, path="checkpoint.md")
    saved_id = uuid4()
    save_resource(
        db.app,
        identity,
        saved_id,
        SaveResource(
            expected_revision=0,
            title="Saved checkpoint",
            url=snapshot.metadata.request_url,
            source_id=original.source_id,
            source_version_id=original.source_version_id,
        ),
    )
    latest, _, _ = source(
        db,
        identity,
        artifact,
        path="checkpoint.md",
        commit="b" * 40,
        store=store,
        content="LangGraph durable execution checkpoint recovery, revised",
    )
    assert latest.source_id == original.source_id
    assert latest.source_version_id != original.source_version_id
    role = draft["snapshot"]["role"]
    other = new_identity(db)
    with workspace_session(db.app, other, read_only=True) as session:
        assert _select_sources(session, other, role)[1] == [latest.source_version_id]

    frozen = convert(db, identity, draft)["snapshot"]
    assert frozen["request"]["source_urls"] == [snapshot.metadata.request_url]
    assert frozen["preparation"]["source_version_ids"] == [str(original.source_version_id)]

    remove_resource(db.app, identity, saved_id, 1)
    with workspace_session(db.app, identity, read_only=True) as session:
        assert _select_sources(session, identity, role)[1] == [latest.source_version_id]
    assert convert(db, identity, draft)["snapshot"] == frozen


def test_react_topic_uses_reviewed_pinned_source_despite_single_overlap():
    identity = WorkspaceContext(uuid4(), uuid4())
    react_version_id = uuid4()
    langgraph_version_id = uuid4()
    react_url = (
        "https://raw.githubusercontent.com/react/react/"
        "89d7b2b4afda0e557dca094fa571779259e853db/README.md"
    )
    rows = (
        {
            "canonical_uri": "https://github.com/react/react#README.md",
            "id": react_version_id,
            "commit_sha": "89d7b2b4afda0e557dca094fa571779259e853db",
            "text": "React",
            "rank": 0.5,
            "saved": False,
            "published_at": "already-published",
        },
        {
            "canonical_uri": "https://github.com/langchain-ai/langgraph#README.md",
            "id": langgraph_version_id,
            "commit_sha": "b" * 40,
            "text": "React",
            "rank": 1.0,
            "saved": False,
            "published_at": "already-published",
        },
    )

    class PublishedRows:
        def mappings(self):
            return iter(rows)

    session = SimpleNamespace(execute=lambda *args, **kwargs: PublishedRows())
    urls, versions = _select_sources(
        session,
        identity,
        {"title": "React 前端工程师", "description": "熟悉 React"},
    )

    assert urls == [react_url]
    assert versions == [react_version_id]


def _published_rows(rows):
    class PublishedRows:
        def mappings(self):
            return iter(rows)

    return SimpleNamespace(execute=lambda *args, **kwargs: PublishedRows())


def test_source_selection_joins_chunks_of_one_document_for_coverage():
    identity = WorkspaceContext(uuid4(), uuid4())
    version_id = uuid4()
    commit = "a" * 40
    rows = (
        {
            "canonical_uri": "https://github.com/acme/java-notes#README.md",
            "id": version_id,
            "commit_sha": commit,
            "text": "Java Kafka producer idempotence",
            "rank": 0.2,
            "saved": True,
        },
        {
            "canonical_uri": "https://github.com/acme/java-notes#README.md",
            "id": version_id,
            "commit_sha": commit,
            "text": "Java Redis cluster failover",
            "rank": 0.4,
            "saved": True,
        },
    )
    urls, versions = _select_sources(
        _published_rows(rows),
        identity,
        {
            "title": "Java 后端工程师",
            "description": "# 岗位要求\nKafka producer idempotence\nRedis cluster failover",
        },
    )
    assert urls == [f"https://raw.githubusercontent.com/acme/java-notes/{commit}/README.md"]
    assert versions == [version_id]


def test_source_selection_prefers_requirement_support_over_lexical_overlap():
    identity = WorkspaceContext(uuid4(), uuid4())
    lexical_id = uuid4()
    supported_id = uuid4()
    rows = (
        {
            "canonical_uri": "https://github.com/acme/lexical#README.md",
            "id": lexical_id,
            "commit_sha": "b" * 40,
            "text": "Java Kafka messages Kafka Kafka",
            "rank": 9.0,
            "saved": True,
        },
        {
            "canonical_uri": "https://github.com/acme/supported#README.md",
            "id": supported_id,
            "commit_sha": "c" * 40,
            "text": "Java Kafka producer idempotence",
            "rank": 0.1,
            "saved": False,
        },
    )
    urls, versions = _select_sources(
        _published_rows(rows),
        identity,
        {"title": "Java 后端工程师", "description": "# 岗位要求\nKafka producer idempotence"},
    )
    assert urls == [f"https://raw.githubusercontent.com/acme/supported/{'c' * 40}/README.md"]
    assert versions == [supported_id]


def test_source_selection_requests_the_anchored_reviewed_document_when_nothing_covers():
    identity = WorkspaceContext(uuid4(), uuid4())
    rows = (
        {
            "canonical_uri": "https://github.com/acme/lexical#README.md",
            "id": uuid4(),
            "commit_sha": "b" * 40,
            "text": "Java Kafka messages Kafka",
            "rank": 1.0,
            "saved": False,
        },
    )
    with pytest.raises(PreparationSourceMissing) as missing:
        _select_sources(
            _published_rows(rows),
            identity,
            {"title": "Java 后端工程师", "description": "# 岗位要求\nKafka producer idempotence"},
        )
    assert missing.value.topic == "Java"


def test_source_selection_keeps_an_already_published_reviewed_document_as_fallback():
    identity = WorkspaceContext(uuid4(), uuid4())
    document = reviewed_learning_document("Java")
    rows = (
        {
            "canonical_uri": f"https://github.com/{document.repository}#{document.file}",
            "id": uuid4(),
            "commit_sha": document.commit,
            "text": "Java Kafka messages Kafka",
            "rank": 1.0,
            "saved": False,
        },
    )
    urls, _ = _select_sources(
        _published_rows(rows),
        identity,
        {"title": "Java 后端工程师", "description": "# 岗位要求\nKafka producer idempotence"},
    )
    assert urls == [document.url]


def test_source_selection_offers_every_reviewed_topic_named_by_the_role():
    identity = WorkspaceContext(uuid4(), uuid4())
    rows = (
        {
            "canonical_uri": "https://github.com/acme/lexical#README.md",
            "id": uuid4(),
            "commit_sha": "b" * 40,
            "text": "Java Kafka messages Kafka",
            "rank": 1.0,
            "saved": False,
        },
    )
    with pytest.raises(PreparationSourceMissing) as missing:
        _select_sources(
            _published_rows(rows),
            identity,
            {
                "title": "Java 后端工程师",
                "description": "# 岗位要求\nKafka producer idempotence\nReact 协作",
            },
        )
    assert missing.value.topic in {"Java", "React"}


def test_source_selection_can_keep_the_lexical_fallback_after_all_replacements_fail():
    identity = WorkspaceContext(uuid4(), uuid4())
    lexical_id = uuid4()
    rows = (
        {
            "canonical_uri": "https://github.com/acme/lexical#README.md",
            "id": lexical_id,
            "commit_sha": "b" * 40,
            "text": "Java Kafka messages Kafka",
            "rank": 1.0,
            "saved": False,
        },
    )
    urls, versions = _select_sources(
        _published_rows(rows),
        identity,
        {"title": "Java 后端工程师", "description": "# 岗位要求\nKafka producer idempotence"},
        allow_fallback=True,
    )
    assert urls == [f"https://raw.githubusercontent.com/acme/lexical/{'b' * 40}/README.md"]
    assert versions == [lexical_id]


def test_reviewed_document_chunks_do_not_need_to_repeat_the_topic_name():
    identity = WorkspaceContext(uuid4(), uuid4())
    document = reviewed_learning_document("Java")
    rows = (
        {
            "canonical_uri": f"https://github.com/{document.repository}#{document.file}",
            "id": uuid4(),
            "commit_sha": document.commit,
            "text": "限流通常用令牌桶或漏桶实现，生产上还要配合监控和降级。",
            "rank": 1.0,
            "saved": False,
        },
    )
    urls, _ = _select_sources(
        _published_rows(rows),
        identity,
        {
            "title": "Java 后端工程师",
            "description": "# 岗位要求\n参与系统稳定性治理，包括超时、重试、降级与限流",
        },
    )
    assert urls == [document.url]


def test_conversion_and_legacy_creation_race_reports_conflict_not_database_error(db, artifact):
    from test_research_planning import profile_input

    identity, draft = preparation(db)
    source(db, identity, artifact)
    task_id = uuid5(
        NAMESPACE_URL, f"cr:preparation:{identity.workspace_id}:{identity.actor_id}:{draft['id']}"
    )
    barrier = Barrier(2, timeout=10)

    def run(which):
        barrier.wait()
        try:
            return (
                convert(db, identity, draft)
                if which == 0
                else create_plan(
                    db.app, identity, task_id, ProfileInput.model_validate(profile_input())
                )
            )
        except (ResearchTaskError, PreparationPlanError) as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, (0, 1)))
    assert sum(isinstance(result, dict) for result in results) == 1
    assert any(
        result in ("task_id_conflict", "preparation_plan_conflict")
        for result in results
        if isinstance(result, str)
    )
    with db.owner.connect() as c:
        for table in ("research_tasks", "research_runs", "research_task_events"):
            assert (
                c.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE workspace_id=:w"),
                    {"w": identity.workspace_id},
                )
                == 1
            )


@pytest.mark.parametrize("checkpoint_mode", ["fresh", "completed", "before_synthesize"])
def test_preparation_uses_frozen_publication_without_embedding_or_refetch(
    db, artifact, monkeypatch, checkpoint_mode
):
    from cr_core.research.workflow import execute_claimed_run

    identity, draft = preparation(
        db, deliverables=["gap_report", "skill_recommendations", "interview_checklist"]
    )
    published, snapshot, store = source(db, identity, artifact, path="synthetic-frozen.md")
    task = convert(db, identity, draft)
    # A subsequent profile version must not change this run's preparation focus.
    replace_profile(
        db.app,
        identity,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=1,
            content={"basics": {"summary": "PostgreSQL query optimization"}},
        ),
    )
    # A newer active publication must not change the approved version.
    source(
        db,
        identity,
        artifact,
        path="synthetic-frozen.md",
        commit="b" * 40,
        store=store,
        content="LangGraph durable execution newer content",
    )
    frozen = search_keywords(
        db.app, identity, "checkpoint recovery", source_version_ids=(published.source_version_id,)
    )
    assert frozen and all(hit.source_version_id == published.source_version_id for hit in frozen)
    assert not search_keywords(
        db.app,
        db.b.context,
        "checkpoint recovery",
        source_version_ids=(published.source_version_id,),
    )
    for value in ((), (published.source_version_id, published.source_version_id)):
        with pytest.raises(SourceError, match="invalid_source_filter"):
            search_keywords(db.app, identity, "checkpoint", source_version_ids=value)
    decide_plan(db.app, identity, UUID(task["task_id"]), 1, task["digest"], "confirmed")
    lease = claim_run(db.app, identity, UUID(task["run_id"]), "synthetic-frozen-worker")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.delenv("research_model_dir", raising=False)
    monkeypatch.setattr("cr_core.research.workflow.storage_client", lambda _: store.client)

    def forbidden(*_args, **_kwargs):
        pytest.fail("Frozen preparation must not invoke network acquisition or embedding")

    for name in (
        "acquire_markdown",
        "publish_snapshot",
        "create_embedding_backend",
        "search_hybrid",
    ):
        monkeypatch.setattr("cr_core.research.workflow." + name, forbidden)
    from cr_core.research.graph import build_research_graph
    from cr_core.research.workflow import checkpoint_for
    from cr_core.sources.retrieval import EvidenceReference, read_evidence

    config = {"configurable": {"thread_id": str(lease.run_id), "checkpoint_ns": ""}}
    seeded_claims = None
    if checkpoint_mode != "fresh":
        refs = tuple(
            EvidenceReference(**{key: getattr(hit, key) for key in EvidenceReference.model_fields})
            for hit in frozen
        )
        with checkpoint_for(settings, identity, lease) as saver:
            graph = build_research_graph(
                lambda _: refs, lambda ref: read_evidence(db.app, identity, store, ref)
            ).compile(
                checkpointer=saver,
                interrupt_before=["synthesize"] if checkpoint_mode == "before_synthesize" else [],
            )
            prior = graph.invoke(
                {"task_id": str(lease.task_id), "run_id": str(lease.run_id), "goal": lease.goal},
                config,
            )
            if checkpoint_mode == "completed":
                seeded_claims = prior["report"]["body"]["claims"]
        monkeypatch.setattr("cr_core.research.workflow._retrieve_research_evidence", forbidden)
    outcome = execute_claimed_run(db.app, identity, lease)
    assert outcome.get("status") == "waiting_user", outcome
    from cr_core.research.user_interaction import (
        SubmitTaskAnswers,
        get_task_interaction,
        save_task_answers,
    )
    from cr_core.research.user_questions import UserAnswer

    view = get_task_interaction(db.app, identity, lease.task_id)
    interaction = view["interaction"]
    command = SubmitTaskAnswers(
        run_id=lease.run_id,
        request_id=uuid4(),
        expected_version=view["task_version"],
        expected_revision=interaction["revision"],
        questions_digest=interaction["questions_digest"],
        answers=[
            UserAnswer(
                question_id=q["id"], status="has_experience", detail="合成私有回答：实现过恢复流程"
            )
            for q in interaction["questions"]
        ],
    )
    first = save_task_answers(db.app, identity, lease.task_id, command, submit=True)
    assert first["continuation"] == "answer_questions" and first["next_batch_no"] == 2
    assert save_task_answers(db.app, identity, lease.task_id, command, submit=True) == first
    assert get_task(db.app, identity, lease.task_id)["status"] == "waiting_user"
    with pytest.raises(FencedRunError):
        claim_run(db.app, identity, lease.run_id, "too-early", expected_delivery_no=1)
    from test_task_user_interaction import request

    receipt = first
    for batch_no, detail in (
        (2, "合成职责：设计失败回放验证"),
        (3, "合成结果：核对恢复后状态一致"),
    ):
        followup = get_task_interaction(db.app, identity, lease.task_id)
        assert followup["interaction"]["batch_no"] == batch_no
        assert followup["interaction"]["completed_batches"] == batch_no - 1
        next_command = request(
            followup,
            final=True,
            answers=[
                UserAnswer(question_id=q["id"], status="has_experience", detail=detail)
                for q in followup["interaction"]["questions"]
            ],
        )
        receipt = save_task_answers(db.app, identity, lease.task_id, next_command, submit=True)
        assert (
            save_task_answers(db.app, identity, lease.task_id, next_command, submit=True) == receipt
        )
        if batch_no == 2:
            assert receipt["continuation"] == "answer_questions"
            assert receipt["next_batch_no"] == 3
    assert receipt["delivery_no"] == 1
    lease = claim_run(
        db.app,
        identity,
        lease.run_id,
        "synthetic-continued-worker",
        expected_delivery_no=receipt["delivery_no"],
    )
    outcome = execute_claimed_run(db.app, identity, lease)
    assert outcome.get("report_id"), outcome
    report = load_report(db.app, identity, UUID(task["task_id"]))
    assert report["body_json"]["adapter"] == "deterministic-copy-v1"
    assert report["role_id"] == draft["snapshot"]["role"]["id"]
    from cr_core.role_insights import role_insights

    assert role_insights(db.app, identity)["reports"] == [
        {"role_id": report["role_id"], "task_id": UUID(task["task_id"])}
    ]
    assert not role_insights(db.app, new_identity(db))["reports"]
    prepared = report["body_json"]["preparation"]
    assert prepared["draft_id"] == draft["id"]
    assert prepared["draft_digest"] == draft["digest"]
    assert [section["kind"] for section in prepared["sections"]] == draft["snapshot"][
        "deliverables"
    ]
    assert all(len(section["items"]) == 2 for section in prepared["sections"])
    assert prepared["sections"][0]["items"][0]["requirement"] == "LangGraph durable execution"
    if seeded_claims is not None:
        assert report["body_json"]["claims"] == seeded_claims
    with checkpoint_for(settings, identity, lease) as saver:
        checkpoint = (
            build_research_graph(lambda _: (), lambda _: "")
            .compile(checkpointer=saver)
            .get_state(config)
        )
        assert "preparation" not in checkpoint.values["report"]["body"]
        assert "合成私有回答" not in str(checkpoint.values)
        assert "合成职责" not in str(checkpoint.values)
        assert "合成结果" not in str(checkpoint.values)
    assert any(
        "合成私有回答" in action
        for section in prepared["sections"]
        for item in section["items"]
        for action in item["actions"]
    )
    actions = [
        action
        for section in prepared["sections"]
        for item in section["items"]
        for action in item["actions"]
    ]
    assert any("合成职责：设计失败回放验证" in action for action in actions)
    assert any("合成结果：核对恢复后状态一致" in action for action in actions)
    for caller in (new_identity(db), db.b.context):
        from cr_core.research.report import ReportError

        with pytest.raises(ReportError, match="report_not_found"):
            load_report(db.app, caller, UUID(task["task_id"]))
    citation_ids = {str(c["chunk_id"]) for c in report["citations"]}
    assert all(
        set(item["citation_ids"]).issubset(citation_ids)
        for section in prepared["sections"]
        for item in section["items"]
    )
    assert report["citations"] and store.client.gets
    assert all(c["source_version_id"] == published.source_version_id for c in report["citations"])
    assert get_task(db.app, identity, UUID(task["task_id"]))["status"] == "succeeded"
    assert (
        get_plan(db.app, identity, UUID(task["task_id"]))["snapshot"]["preparation"]["draft_id"]
        == draft["id"]
    )


def test_revoked_preparation_source_fails_instead_of_substitution(db, artifact):
    from cr_core.research.workflow import _frozen_preparation_sources

    identity, draft = preparation(db)
    published, _, _ = source(db, identity, artifact)
    task = convert(db, identity, draft)
    plan = PlanSnapshot.model_validate(task["snapshot"])
    with db.owner.begin() as c:
        c.execute(
            text("UPDATE sources SET status='disabled' WHERE id=:id"), {"id": published.source_id}
        )
    with pytest.raises(SourceError, match="preparation_source_unavailable"):
        _frozen_preparation_sources(db.app, identity, plan)


def test_preparation_context_is_original_owner_scoped_and_digest_bound(db, artifact):
    from cr_core.research.preparation_context import load_preparation_context
    from cr_core.tenancy import workspace_session

    identity, draft = preparation(db)
    source(db, identity, artifact)
    task = convert(db, identity, draft)
    plan = PlanSnapshot.model_validate(task["snapshot"])
    with workspace_session(db.app, identity, read_only=True) as session:
        context = load_preparation_context(session, identity, plan)
        assert context.binding.draft_id == UUID(draft["id"])
        assert context.focus[0].role_requirement == "LangGraph durable execution"
    other = new_identity(db)
    for actor in (other, db.b.context):
        with workspace_session(db.app, actor, read_only=True) as session:
            with pytest.raises(ResearchTaskError, match="preparation_context_unavailable"):
                load_preparation_context(session, actor, plan)
    for field, value in (
        ("draft_digest", "f" * 64),
        ("role_revision", 99),
        ("profile_revision", 99),
        ("deliverables", ["gap_report"]),
    ):
        changed = plan.model_copy(
            update={"preparation": plan.preparation.model_copy(update={field: value})}
        )
        with workspace_session(db.app, identity, read_only=True) as session:
            with pytest.raises(ResearchTaskError, match="preparation_binding_invalid"):
                load_preparation_context(session, identity, changed)


@pytest.mark.parametrize("use_background", [True, False])
def test_interview_expression_read_uses_the_frozen_profile_and_owner(db, artifact, use_background):
    from cr_core.preferences import SavePreferences, save_preferences
    from cr_core.research.preparation_context import load_preparation_context, preparation_body
    from cr_core.research.report import load_interview_expressions
    from cr_core.tenancy import workspace_session

    identity = new_identity(db)
    save_preferences(
        db.app,
        identity,
        SavePreferences(expected_revision=0, use_personal_background=use_background),
    )
    identity, draft = preparation(db, identity)
    source(db, identity, artifact)
    task = convert(db, identity, draft)
    if not use_background:
        assert all(
            item["status"] == "not_mentioned" and not item["related_background"]
            for item in draft["snapshot"]["preparation_focus"]
        )
        assert "开发 LangGraph 应用" not in str(task["snapshot"])
        assert task["snapshot"]["request"]["profile"][0]["evidence_status"] == "insufficient"
    decide_plan(db.app, identity, UUID(task["task_id"]), 1, task["digest"], "confirmed")
    plan = PlanSnapshot.model_validate(task["snapshot"])
    with workspace_session(db.app, identity, read_only=True) as session:
        context = load_preparation_context(session, identity, plan)
        report_body = preparation_body(context, ())
    replace_profile(
        db.app,
        identity,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=1,
            content={"basics": {"summary": "Updated profile"}},
        ),
    )
    report = {
        "task_id": UUID(task["task_id"]),
        "run_id": UUID(task["run_id"]),
        "body_json": {"preparation": report_body},
    }
    expressions = load_interview_expressions(db.app, identity, report)
    assert expressions["role_title"] == "LangGraph 应用工程师"
    if use_background:
        assert expressions["outlines"][0]["source"]["excerpt"] == "开发 LangGraph 应用"
    else:
        assert all("source" not in item for item in expressions["outlines"])
    assert expressions["outlines"][2]["requirement"]["line"] == 1
    assert load_interview_expressions(db.app, new_identity(db), report) is None


def test_persist_rejects_unbound_or_tampered_preparation_report(db, artifact):
    from cr_core.research.preparation_context import load_preparation_context, preparation_body
    from cr_core.research.report import ReportDraft, ReportError, persist_report
    from cr_core.tenancy import workspace_session

    identity, draft = preparation(db)
    source(db, identity, artifact)
    task = convert(db, identity, draft)
    decide_plan(db.app, identity, UUID(task["task_id"]), 1, task["digest"], "confirmed")
    lease = claim_run(db.app, identity, UUID(task["run_id"]), "synthetic-preparation-gate")
    plan = PlanSnapshot.model_validate(lease.input_snapshot)
    with workspace_session(db.app, identity, read_only=True) as session:
        context = load_preparation_context(session, identity, plan)
    body = {
        "schema_version": "research-report-v1",
        "adapter": "deterministic-copy-v1",
        "goal": lease.goal,
        "claims": [],
        "unknowns": ["没有可核验原文"],
    }
    with pytest.raises(ReportError, match="preparation_report_mismatch"):
        persist_report(db.app, identity, lease, ReportDraft(body, ()), outcome="partial")
    prepared = preparation_body(context, ())
    prepared["sections"][0]["items"][0]["actions"] = ["虚构已掌握"]
    with pytest.raises(ReportError, match="preparation_report_mismatch"):
        persist_report(
            db.app,
            identity,
            lease,
            ReportDraft({**body, "preparation": prepared}, ()),
            outcome="partial",
        )
    with db.owner.connect() as c:
        assert (
            c.scalar(
                text("SELECT count(*) FROM research_reports WHERE task_id=:t"),
                {"t": UUID(task["task_id"])},
            )
            == 0
        )
    good = ReportDraft({**body, "preparation": preparation_body(context, ())}, ())
    for tampered in ({**good.body, "unexpected": "text"}, {**good.body, "goal": "changed"}):
        with pytest.raises(ResearchTaskError, match="invalid_preparation_report_schema"):
            persist_report(db.app, identity, lease, ReportDraft(tampered, ()), outcome="partial")
    persist_report(db.app, identity, lease, good, outcome="partial")
    assert get_task(db.app, identity, UUID(task["task_id"]))["status"] == "partial"
